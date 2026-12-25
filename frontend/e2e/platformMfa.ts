/**
 * Phase 20: the platform console always asks for a second factor. E2E specs sign the seeded
 * platform owner in like a person with an authenticator app would: the TOTP secret captured at
 * enrolment is kept in a local file (``e2e/.auth/``, never committed) and codes are computed here.
 *
 * The server refuses a code whose time step was already used, so platform sign-ins from parallel
 * workers are serialised with a lock directory and each takes the next unused step.
 *
 * If the secret file is lost while the dev database still has the owner enrolled, reset the
 * owner with the break-glass command and run the specs again:
 *   docker compose exec backend python -m app.scripts.platform_mfa_reset \
 *     --email owner@platform.example.com --operator "E2E" --reason "E2E secret file lost"
 */
import { createHmac } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const DIR = join(dirname(fileURLToPath(import.meta.url)), ".auth");
const STATE = join(DIR, "platform-owner-totp.json");
const LOCK = join(DIR, "platform-owner.lock");
const STEP_SECONDS = 30;
const DRIFT_STEPS = 1;

interface State {
  secret: string | null;
  lastStep: number;
}

function base32Decode(input: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const ch of input.replace(/=+$/, "").toUpperCase()) {
    const v = alphabet.indexOf(ch);
    if (v < 0) throw new Error("Invalid base32 secret");
    bits += v.toString(2).padStart(5, "0");
  }
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}

export function totpAt(secret: string, step: number): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const mac = createHmac("sha1", base32Decode(secret)).update(counter).digest();
  const offset = mac[mac.length - 1]! & 0x0f;
  const value = (mac.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return value.toString().padStart(6, "0");
}

const currentStep = () => Math.floor(Date.now() / 1000 / STEP_SECONDS);
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

function readState(): State {
  if (!existsSync(STATE)) return { secret: null, lastStep: 0 };
  return JSON.parse(readFileSync(STATE, "utf8")) as State;
}

function writeState(state: State) {
  mkdirSync(DIR, { recursive: true });
  writeFileSync(STATE, JSON.stringify(state), { mode: 0o600 });
}

/** Run ``fn`` while holding the cross-worker lock (a directory: creating it is atomic). */
export async function withPlatformLock<T>(fn: () => Promise<T>): Promise<T> {
  mkdirSync(DIR, { recursive: true });
  for (;;) {
    try {
      mkdirSync(LOCK);
      break;
    } catch {
      // A lock left by a crashed worker is broken after two minutes.
      try {
        if (Date.now() - statSync(LOCK).mtimeMs > 120_000) rmSync(LOCK, { recursive: true, force: true });
      } catch {
        /* removed meanwhile */
      }
      await sleep(250);
    }
  }
  try {
    return await fn();
  } finally {
    rmSync(LOCK, { recursive: true, force: true });
  }
}

export function savedSecret(): string | null {
  return readState().secret;
}

export function saveSecret(secret: string) {
  // The enrolment code uses the current step.
  writeState({ secret, lastStep: currentStep() });
}

/** A code for the next unused time step (waits for a new step when needed). Call under the lock. */
export async function nextCode(): Promise<string> {
  const state = readState();
  if (!state.secret) throw new Error("No saved platform-owner TOTP secret (see e2e/platformMfa.ts)");
  for (;;) {
    const now = currentStep();
    const step = Math.max(now - DRIFT_STEPS + 1, state.lastStep + 1);
    if (step <= now) {
      writeState({ secret: state.secret, lastStep: step });
      return totpAt(state.secret, step);
    }
    await sleep(1000);
  }
}

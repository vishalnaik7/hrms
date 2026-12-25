import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PushCard } from "@/features/hr/PushCard";
import { routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(navigator, "serviceWorker");
});

function fakeBrowser() {
  const sub = {
    endpoint: "https://fcm.googleapis.com/fcm/send/abc",
    toJSON: () => ({ endpoint: "https://fcm.googleapis.com/fcm/send/abc", keys: { p256dh: "BPUB", auth: "AUTH" } }),
    unsubscribe: vi.fn(async () => true),
  };
  const subscribe = vi.fn(async () => sub);
  const registration = { pushManager: { getSubscription: async () => null, subscribe } };
  Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: { getRegistration: async () => registration } });
  vi.stubGlobal("PushManager", function PushManager() {});
  vi.stubGlobal("Notification", { requestPermission: async () => "granted" });
  return { sub, subscribe };
}

describe("PushCard", () => {
  it("says when push is not set up", async () => {
    routeFetch(fetchMock, { "GET /api/v1/me/push": () => jsonResponse({ enabled: false, public_key: null, devices: 0 }) });
    renderWithProviders(<PushCard />);
    expect(await screen.findByText(/not set up for this installation/)).toBeInTheDocument();
  });

  it("subscribes this device with the server key and sends only the browser's subscription", async () => {
    const user = userEvent.setup();
    const { subscribe } = fakeBrowser();
    let posted: unknown = null;
    routeFetch(fetchMock, {
      "GET /api/v1/me/push": () => jsonResponse({ enabled: true, public_key: "AQID", devices: 0 }),
      "POST /api/v1/me/push/subscriptions": (init) => ((posted = JSON.parse(String(init?.body))), jsonResponse({ enabled: true, public_key: "AQID", devices: 1 })),
    });
    renderWithProviders(<PushCard />);
    expect(await screen.findByText(/names and details stay in the app/)).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Turn on for this device" }));
    await waitFor(() => expect(posted).toEqual({ endpoint: "https://fcm.googleapis.com/fcm/send/abc", keys: { p256dh: "BPUB", auth: "AUTH" } }));
    const options = (subscribe.mock.calls[0] as unknown as [PushSubscriptionOptionsInit])[0];
    expect(options.userVisibleOnly).toBe(true);
    expect(Array.from(options.applicationServerKey as Uint8Array)).toEqual([1, 2, 3]);
    expect(await screen.findByRole("button", { name: "Turn off on this device" })).toBeInTheDocument();
  });
});

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Camera, MapPin, ShieldCheck } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { ApiError } from "@/api/client";
import { verificationApi } from "@/api/strength";
import { attendanceApi } from "@/api/time";
import { toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Button } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import type { MyVerificationPolicy } from "@/types/strength";
import type { TodayStatus } from "@/types/time";

type Kind = "in" | "out";

/** Clock in/out that asks for the company's selfie/location checks when it uses them.
 *  Without checks (or for exempt employees) it is the ordinary punch. */
export function usePunch(onDone: (data: TodayStatus, kind: Kind) => void) {
  const qc = useQueryClient();
  const policy = useQuery({ queryKey: ["attendance", "verification", "mine"], queryFn: verificationApi.mine, staleTime: 60_000, retry: false });
  const [dialog, setDialog] = useState<Kind | null>(null);
  const needsChecks = (p?: MyVerificationPolicy) => !!p && !p.exempt && (p.selfie_mode !== "off" || p.location_mode !== "off");
  const plain = useMutation({
    mutationFn: (kind: Kind) => (kind === "in" ? attendanceApi.clockIn() : attendanceApi.clockOut()),
    onSuccess: (data, kind) => onDone(data, kind),
    onError: (err, kind) => {
      if (err instanceof ApiError && err.code === "verification_required") {
        qc.invalidateQueries({ queryKey: ["attendance", "verification", "mine"] });
        setDialog(kind);
      } else toast(errorMessage(err, "Could not record the punch"), "error");
    },
  });
  const start = (kind: Kind) => (needsChecks(policy.data) ? setDialog(kind) : plain.mutate(kind));
  const element =
    dialog && policy.data ? (
      <VerifiedPunchDialog
        kind={dialog}
        policy={policy.data}
        onClose={() => setDialog(null)}
        onDone={(data) => {
          setDialog(null);
          onDone(data, dialog);
        }}
      />
    ) : null;
  return { start, isPending: plain.isPending, element };
}

type Reading = { latitude: number; longitude: number; accuracy: number } | { error: "permission_denied" | "unavailable" | "timeout" | "unsupported" };

function readLocation(): Promise<Reading> {
  if (!("geolocation" in navigator)) return Promise.resolve({ error: "unsupported" });
  return new Promise((resolve) =>
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ latitude: p.coords.latitude, longitude: p.coords.longitude, accuracy: Math.round(p.coords.accuracy) }),
      (e) => resolve({ error: e.code === e.PERMISSION_DENIED ? "permission_denied" : e.code === e.TIMEOUT ? "timeout" : "unavailable" }),
      { enableHighAccuracy: true, timeout: 15_000, maximumAge: 0 },
    ),
  );
}

const LOCATION_ERRORS: Record<string, string> = {
  permission_denied: "Location access was denied. Allow it in your browser settings, or ask HR for an exemption.",
  unavailable: "Your location could not be determined. Try again near a window or outdoors.",
  timeout: "Reading your location took too long. Try again.",
  unsupported: "This browser cannot share a location.",
};

function VerifiedPunchDialog({ kind, policy, onClose, onDone }: { kind: Kind; policy: MyVerificationPolicy; onClose: () => void; onDone: (d: TodayStatus) => void }) {
  const qc = useQueryClient();
  const wantSelfie = policy.selfie_mode !== "off";
  const wantLocation = policy.location_mode !== "off";
  const [reading, setReading] = useState<Reading | null>(null);
  const [locating, setLocating] = useState(false);
  const [check, setCheck] = useState<string | null>(null);
  const [photo, setPhoto] = useState<Blob | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);

  const stopCamera = () => {
    stream.current?.getTracks().forEach((t) => t.stop());
    stream.current = null;
    setStreaming(false);
  };
  useEffect(() => () => stopCamera(), []);
  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview); }, [preview]);

  const consent = useMutation({
    mutationFn: (k: "selfie" | "location") => verificationApi.consent(k, policy.consent_version),
    onSuccess: (p) => qc.setQueryData(["attendance", "verification", "mine"], p),
    onError: (e) => toast(errorMessage(e, "Could not record your agreement"), "error"),
  });

  const locate = async () => {
    setLocating(true);
    setCheck(null);
    const r = await readLocation();
    setReading(r);
    setLocating(false);
    if ("latitude" in r) {
      try {
        const c = await verificationApi.check({ latitude: r.latitude, longitude: r.longitude, accuracy_m: r.accuracy });
        setCheck(
          c.result === "inside" ? `You are at ${c.geofence}.`
          : c.result === "low_accuracy" ? `Location accuracy is ${r.accuracy} m; at most ${c.max_accuracy_m} m is needed.`
          : c.result === "outside" ? `You are about ${c.distance_m} m outside ${c.geofence}.${c.accepted ? " The punch will be recorded for review." : ""}`
          : "No work location is set up to compare with.",
        );
      } catch {
        setCheck(null);
      }
    }
  };

  const openCamera = async () => {
    setCameraError(null);
    try {
      stream.current = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "user" }, audio: false });
      if (video.current) {
        video.current.srcObject = stream.current;
        await video.current.play();
      }
      setStreaming(true);
    } catch {
      setCameraError("The camera could not be opened. You can choose a photo instead, or continue without one.");
    }
  };
  const capture = () => {
    const v = video.current;
    if (!v) return;
    const canvas = document.createElement("canvas");
    canvas.width = Math.min(v.videoWidth, 960);
    canvas.height = Math.round((canvas.width / v.videoWidth) * v.videoHeight);
    canvas.getContext("2d")?.drawImage(v, 0, 0, canvas.width, canvas.height);
    canvas.toBlob((b) => {
      if (b) (setPhoto(b), setPreview(URL.createObjectURL(b)));
      stopCamera();
    }, "image/jpeg", 0.85);
  };

  const submit = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.set("source", "web");
      if (reading && "latitude" in reading) {
        form.set("latitude", String(reading.latitude));
        form.set("longitude", String(reading.longitude));
        form.set("accuracy_m", String(reading.accuracy));
      } else if (reading && "error" in reading) form.set("location_error", reading.error);
      if (photo) form.set("selfie", photo, "selfie.jpg");
      else if (wantSelfie) form.set("selfie_error", cameraError ? "camera_unavailable" : "skipped");
      return verificationApi.punch(kind, form);
    },
    onSuccess: (d) => (stopCamera(), toast(kind === "in" ? "Clocked in." : "Clocked out."), onDone(d)),
    onError: (e) => toast(errorMessage(e, "Could not record the punch"), "error"),
  });

  const needConsent = (wantSelfie && !policy.selfie_consent) || (wantLocation && !policy.location_consent);
  const locationOk = !wantLocation || policy.location_mode === "optional" || reading !== null;
  return (
    <Dialog title={kind === "in" ? "Clock in" : "Clock out"} onClose={() => (stopCamera(), onClose())} wide>
      <div className="space-y-5 text-sm">
        <div className="rounded-lg bg-brand-50 p-3 text-slate-700">
          <p className="flex items-start gap-2"><ShieldCheck className="mt-0.5 size-4 shrink-0 text-brand-700" aria-hidden="true" /> {policy.purpose_text}</p>
          <p className="mt-2 text-xs text-slate-600">
            Photos are kept {policy.selfie_retention_days} days and precise locations {policy.location_retention_days} days. No face recognition is used.
          </p>
        </div>
        {needConsent ? (
          <div className="space-y-3">
            {wantSelfie && !policy.selfie_consent && (
              <Button variant="secondary" loading={consent.isPending && consent.variables === "selfie"} onClick={() => consent.mutate("selfie")}>I agree to the photo check</Button>
            )}
            {wantLocation && !policy.location_consent && (
              <Button variant="secondary" loading={consent.isPending && consent.variables === "location"} onClick={() => consent.mutate("location")}>I agree to the location check</Button>
            )}
            <p className="text-xs text-slate-500">If you do not want to use these checks, ask HR for an exemption. You can withdraw your agreement in My account.</p>
          </div>
        ) : (
          <>
            {wantLocation && (
              <section aria-labelledby="vp-loc">
                <h3 id="vp-loc" className="flex items-center gap-2 font-semibold text-slate-900"><MapPin className="size-4" aria-hidden="true" /> Location {policy.location_mode === "optional" && <span className="text-xs font-normal text-slate-500">(optional)</span>}</h3>
                <p className="mt-1 text-slate-600">Read once, only now. It is never tracked in the background.</p>
                <Button className="mt-2" variant="secondary" loading={locating} onClick={locate}>{reading ? "Read again" : "Share my location"}</Button>
                {reading && "error" in reading && <div className="mt-2"><Alert>{LOCATION_ERRORS[reading.error]}</Alert></div>}
                {reading && "latitude" in reading && <p className="mt-2 text-slate-700" role="status">{check ?? `Location read (±${reading.accuracy} m).`}</p>}
              </section>
            )}
            {wantSelfie && (
              <section aria-labelledby="vp-cam">
                <h3 id="vp-cam" className="flex items-center gap-2 font-semibold text-slate-900"><Camera className="size-4" aria-hidden="true" /> Photo {policy.selfie_mode === "optional" && <span className="text-xs font-normal text-slate-500">(optional)</span>}</h3>
                <p className="mt-1 text-slate-600">Seen only by authorised HR reviewers. A missing photo never stops your attendance from being recorded.</p>
                <video ref={video} className={streaming ? "mt-2 w-full max-w-sm rounded-lg bg-slate-900" : "hidden"} playsInline muted aria-label="Camera preview" />
                {preview && <img src={preview} alt="Your photo" className="mt-2 w-40 rounded-lg" />}
                <div className="mt-2 flex flex-wrap gap-2">
                  {!streaming && <Button variant="secondary" onClick={openCamera}>{photo ? "Retake" : "Open camera"}</Button>}
                  {streaming && <Button onClick={capture}>Take photo</Button>}
                  <label className="inline-flex min-h-10 cursor-pointer items-center rounded-lg px-3 text-sm font-medium text-brand-700 hover:bg-brand-50">
                    Choose a photo
                    <input type="file" accept="image/png,image/jpeg,image/webp" capture="user" className="sr-only" onChange={(e) => { const f = e.target.files?.[0]; if (f) (setPhoto(f), setPreview(URL.createObjectURL(f))); }} />
                  </label>
                </div>
                {cameraError && <p className="mt-2 text-warning">{cameraError}</p>}
              </section>
            )}
            <div className="flex justify-end gap-3 border-t border-slate-100 pt-4">
              <Button variant="secondary" onClick={() => (stopCamera(), onClose())}>Cancel</Button>
              <Button loading={submit.isPending} disabled={!locationOk} onClick={() => submit.mutate()}>{kind === "in" ? "Clock in" : "Clock out"}</Button>
            </div>
          </>
        )}
      </div>
    </Dialog>
  );
}

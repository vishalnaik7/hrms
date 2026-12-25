import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { meApi } from "@/api/ess";
import { toast } from "@/components/feedback";
import { Button, Card } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";

function keyBytes(base64url: string): Uint8Array<ArrayBuffer> {
  const padded = (base64url + "=".repeat((4 - (base64url.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(padded);
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

const supported = () => typeof window !== "undefined" && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

/** Browser push for this device. Pushes say only "You have a new notification" — details stay in the app. */
export function PushCard() {
  const qc = useQueryClient();
  const config = useQuery({ queryKey: ["me", "push"], queryFn: meApi.push });
  const [registration, setRegistration] = useState<ServiceWorkerRegistration | null | undefined>(undefined);
  const [subscription, setSubscription] = useState<PushSubscription | null>(null);

  useEffect(() => {
    if (!supported()) return setRegistration(null);
    navigator.serviceWorker
      .getRegistration()
      .then(async (reg) => {
        setRegistration(reg ?? null);
        setSubscription(reg ? await reg.pushManager.getSubscription() : null);
      })
      .catch(() => setRegistration(null));
  }, []);

  const turnOn = useMutation({
    mutationFn: async () => {
      if (!registration || !config.data?.public_key) throw new Error("Push is not available on this device.");
      if ((await Notification.requestPermission()) !== "granted") throw new Error("Notifications are blocked for this site in your browser settings.");
      const sub = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(config.data.public_key) });
      const json = sub.toJSON();
      try {
        const result = await meApi.pushSubscribe({ endpoint: sub.endpoint, keys: { p256dh: json.keys?.p256dh ?? "", auth: json.keys?.auth ?? "" } });
        return { sub, result };
      } catch (err) {
        await sub.unsubscribe().catch(() => undefined);
        throw err;
      }
    },
    onSuccess: ({ sub, result }) => {
      setSubscription(sub);
      qc.setQueryData(["me", "push"], result);
      toast("Push notifications are on for this device.");
    },
    onError: (err) => toast(errorMessage(err, "Could not turn on push notifications"), "error"),
  });

  const turnOff = useMutation({
    mutationFn: async () => {
      if (!subscription) return null;
      const endpoint = subscription.endpoint;
      await subscription.unsubscribe().catch(() => undefined);
      return meApi.pushUnsubscribe(endpoint);
    },
    onSuccess: (result) => {
      setSubscription(null);
      if (result) qc.setQueryData(["me", "push"], result);
      toast("Push notifications are off for this device.");
    },
    onError: (err) => toast(errorMessage(err, "Could not turn off push notifications"), "error"),
  });

  if (config.isLoading || registration === undefined) return null;
  const busy = turnOn.isPending || turnOff.isPending;
  return (
    <Card title="Push notifications">
      <p className="mb-3 text-sm text-slate-600">
        A browser notification saying only that something new is waiting — names and details stay in the app.
        {config.data ? ` On for ${config.data.devices} of your devices.` : ""}
      </p>
      {!config.data?.enabled ? (
        <p className="text-sm text-slate-500">Push notifications are not set up for this installation.</p>
      ) : !registration ? (
        <p className="text-sm text-slate-500">This browser does not support push notifications here. Use the installed app or a current browser over HTTPS.</p>
      ) : subscription ? (
        <Button variant="secondary" onClick={() => turnOff.mutate()} disabled={busy}>
          Turn off on this device
        </Button>
      ) : (
        <Button onClick={() => turnOn.mutate()} disabled={busy}>
          Turn on for this device
        </Button>
      )}
    </Card>
  );
}

export interface Env {
  BACKEND_API_URL: string;
  WORKER_SERVICE_TOKEN: string;
  SCHEDULER_LOCK: DurableObjectNamespace;
}

/**
 * Durable Object providing an atomic lease lock to prevent overlapping cron dispatches.
 */
export class SchedulerLock implements DurableObject {
  constructor(private readonly state: DurableObjectState) {}

  async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url);
    const now = Date.now();
    const leaseMs = 90_000;

    if (url.pathname === "/acquire") {
      const heldUntil = (await this.state.storage.get<number>("held_until")) ?? 0;
      if (heldUntil > now) {
        return Response.json({ acquired: false, heldUntil }, { status: 409 });
      }
      await this.state.storage.put("held_until", now + leaseMs);
      return Response.json({ acquired: true, heldUntil: now + leaseMs });
    }

    if (url.pathname === "/release") {
      await this.state.storage.delete("held_until");
      return Response.json({ released: true });
    }

    return new Response("Not Found", { status: 404 });
  }
}

async function dispatchTick(env: Env, workerId: string): Promise<void> {
  const lockId = env.SCHEDULER_LOCK.idFromName("global-cron-lock");
  const lock = env.SCHEDULER_LOCK.get(lockId);

  const acquire = await lock.fetch("https://lock/acquire", { method: "POST" });
  if (!acquire.ok) {
    return; // Previous tick still active
  }

  try {
    const response = await fetch(`${env.BACKEND_API_URL.replace(/\/$/, "")}/api/v1/automation/worker/tick/`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Worker-Token": env.WORKER_SERVICE_TOKEN,
      },
      body: JSON.stringify({ worker_id: workerId }),
    });
    if (!response.ok) {
      console.error(`Backend tick returned status ${response.status}`);
    }
  } finally {
    await lock.fetch("https://lock/release", { method: "POST" });
  }
}

export default {
  async scheduled(controller: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(dispatchTick(env, `cf-cron-${controller.cron}`));
  },
  async fetch(): Promise<Response> {
    return Response.json({ service: "affiliatepilot-scheduler", status: "ready" });
  },
};

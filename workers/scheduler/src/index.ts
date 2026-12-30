export interface Env {
  BACKEND_API_URL: string;
  WORKER_SERVICE_TOKEN: string;
  SCHEDULER_LOCK: DurableObjectNamespace;
  GITHUB_ACTIONS_TOKEN?: string;
  GITHUB_REPOSITORY?: string;
  GITHUB_REF?: string;
}

interface DispatchCandidate {
  job_id: string;
  workspace_id?: string;
  job_type: string;
  workflow: string;
  inputs: Record<string, string>;
  manual_render?: boolean;
}

interface TickResponse {
  recovered_stale_jobs?: number;
  dispatched_render_jobs?: Array<Record<string, unknown>>;
  dispatch_candidates?: DispatchCandidate[];
}

const ALLOWED_WORKFLOWS = new Set(["image-render.yml", "video-render.yml"]);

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

function sanitizeErrorMessage(raw: string): string {
  return raw
    .replace(/gh[pousr]_[A-Za-z0-9_]+/g, "[REDACTED]")
    .replace(/Bearer\s+[A-Za-z0-9._-]+/gi, "Bearer [REDACTED]")
    .slice(0, 220);
}

async function markJobDispatched(
  env: Env,
  jobId: string,
  dispatcher: string,
  error?: string
): Promise<void> {
  const baseUrl = env.BACKEND_API_URL.replace(/\/$/, "");
  try {
    await fetch(`${baseUrl}/api/v1/automation/worker/mark-dispatched/`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Worker-Token": env.WORKER_SERVICE_TOKEN,
      },
      body: JSON.stringify({
        job_id: jobId,
        dispatcher,
        ...(error ? { error: sanitizeErrorMessage(error) } : {}),
      }),
    });
  } catch (err) {
    console.error(
      `Failed to mark job ${jobId} dispatched: ${
        err instanceof Error ? sanitizeErrorMessage(err.message) : "network error"
      }`
    );
  }
}

async function dispatchGitHubCandidate(
  env: Env,
  candidate: DispatchCandidate
): Promise<boolean> {
  const token = env.GITHUB_ACTIONS_TOKEN?.trim();
  const repo = env.GITHUB_REPOSITORY?.trim();
  if (!token || !repo || !candidate.job_id) {
    return false;
  }
  if (!ALLOWED_WORKFLOWS.has(candidate.workflow)) {
    await markJobDispatched(env, candidate.job_id, "cloudflare-scheduler", "Disallowed workflow name");
    return false;
  }
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repo)) {
    console.error("Invalid GITHUB_REPOSITORY format configured on scheduler.");
    return false;
  }

  const ref = env.GITHUB_REF?.trim() || "main";
  const endpoint = `https://api.github.com/repos/${repo}/actions/workflows/${candidate.workflow}/dispatches`;
  try {
    const res = await fetch(endpoint, {
      method: "POST",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${token}`,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "AffiliatePilot-Scheduler/1.0",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        ref,
        inputs: candidate.inputs,
      }),
    });
    if (res.status === 204 || res.ok) {
      await markJobDispatched(env, candidate.job_id, `cloudflare-${candidate.workflow}`);
      return true;
    }
    const bodyText = sanitizeErrorMessage(await res.text().catch(() => ""));
    await markJobDispatched(
      env,
      candidate.job_id,
      "cloudflare-scheduler",
      `GitHub dispatch HTTP ${res.status}${bodyText ? `: ${bodyText}` : ""}`
    );
    return false;
  } catch (err) {
    await markJobDispatched(
      env,
      candidate.job_id,
      "cloudflare-scheduler",
      err instanceof Error ? err.message : "GitHub dispatch request failed"
    );
    return false;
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
    const baseUrl = env.BACKEND_API_URL.replace(/\/$/, "");
    const response = await fetch(`${baseUrl}/api/v1/automation/worker/tick/`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Worker-Token": env.WORKER_SERVICE_TOKEN,
      },
      body: JSON.stringify({
        worker_id: workerId,
        dispatch_render_jobs: true,
        claim_inline: false,
      }),
    });
    if (!response.ok) {
      console.error(`Backend tick returned status ${response.status}`);
      return;
    }

    const payload = (await response.json().catch(() => ({}))) as TickResponse;
    const candidates = Array.isArray(payload.dispatch_candidates)
      ? payload.dispatch_candidates
      : [];

    if (candidates.length > 0 && env.GITHUB_ACTIONS_TOKEN && env.GITHUB_REPOSITORY) {
      let dispatched = 0;
      for (const candidate of candidates.slice(0, 5)) {
        const ok = await dispatchGitHubCandidate(env, candidate);
        if (ok) dispatched += 1;
      }
      console.log(`Scheduler dispatched ${dispatched}/${candidates.length} render candidate(s).`);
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

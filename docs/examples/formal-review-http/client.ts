/**
 * 形式审查 HTTP 客户端示例（TypeScript）
 *
 * - 适用于浏览器或 Node 18+（全局 fetch）
 * - 请将 BASE_URL / API_KEY 改为联调环境；未开启 API Key 时传空字符串即可
 */

export type PollState = "queued" | "running" | "completed" | "failed";

export interface CreateJobQueued {
  job_id: string;
  status: "queued";
}

/** 未完成态 */
export interface JobPending {
  job_id: string;
  status: "queued" | "running";
}

export interface JobFailed {
  job_id: string;
  status: "failed";
  error: Record<string, unknown>;
}

/** completed 载荷字段众多，此处仅示意；前端可用 openapi.json 生成类型或按需收窄 */
export interface JobCompleted {
  schema_version: string;
  job_id: string;
  status: "completed";
  [key: string]: unknown;
}

export type PollJobResponse = JobPending | JobFailed | JobCompleted;

const BASE_URL = "http://127.0.0.1:8080";
/** 服务端未配置 FORMAL_REVIEW_API_KEYS 时留空 */
const API_KEY = "";

function headers(): HeadersInit {
  const h: Record<string, string> = {
    Accept: "application/json",
  };
  if (API_KEY.trim()) {
    h["X-API-Key"] = API_KEY.trim();
  }
  return h;
}

async function parseJsonSafe(res: Response): Promise<unknown> {
  const text = await res.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return { _raw: text };
  }
}

/**
 * multipart 提交 PDF（可选自定义规则 JSON File、占位参数、补充 prompt）
 */
export async function createFormalReviewJob(input: {
  pdf: Blob | File;
  rulesJsonFile?: File | null;
  rulesetParameters?: Record<string, unknown>;
  prompt?: string;
}): Promise<CreateJobQueued> {
  const form = new FormData();
  form.append("document", input.pdf);
  if (input.rulesJsonFile) {
    form.append("rules", input.rulesJsonFile);
  }
  if (input.rulesetParameters && Object.keys(input.rulesetParameters).length > 0) {
    form.append("ruleset_parameters", JSON.stringify(input.rulesetParameters));
  }
  if (input.prompt?.trim()) {
    form.append("prompt", input.prompt.trim());
  }

  const res = await fetch(`${BASE_URL}/v1/formal-review/jobs`, {
    method: "POST",
    headers: headers(),
    body: form,
  });

  const body = await parseJsonSafe(res);
  if (res.status === 429) {
    const retry = res.headers.get("Retry-After");
    throw new Error(`rate_limited: Retry-After=${retry ?? "?"}`);
  }
  if (!res.ok) {
    throw new Error(`create_job_failed: ${res.status} ${JSON.stringify(body)}`);
  }
  const o = body as CreateJobQueued;
  if (!o?.job_id || o.status !== "queued") {
    throw new Error(`unexpected_create_response: ${JSON.stringify(body)}`);
  }
  return o;
}

export async function getFormalReviewJob(jobId: string): Promise<PollJobResponse> {
  const res = await fetch(`${BASE_URL}/v1/formal-review/jobs/${encodeURIComponent(jobId)}`, {
    method: "GET",
    headers: headers(),
  });
  const body = (await parseJsonSafe(res)) as PollJobResponse | { detail?: unknown };
  if (res.status === 404) {
    throw new Error(`job_not_found: ${jobId}`);
  }
  if (!res.ok) {
    throw new Error(`get_job_failed: ${res.status} ${JSON.stringify(body)}`);
  }
  const st = (body as { status?: string }).status;
  if (st !== "queued" && st !== "running" && st !== "failed" && st !== "completed") {
    throw new Error(`unexpected_job_shape: ${JSON.stringify(body)}`);
  }
  return body as PollJobResponse;
}

export async function pollUntilTerminal(
  jobId: string,
  options?: { intervalMs?: number; maxWaitMs?: number }
): Promise<JobCompleted | JobFailed> {
  const intervalMs = options?.intervalMs ?? 2500;
  const maxWaitMs = options?.maxWaitMs ?? 1200_000;
  const t0 = Date.now();

  for (;;) {
    const j = await getFormalReviewJob(jobId);
    if (j.status === "completed" || j.status === "failed") {
      return j;
    }
    if (Date.now() - t0 > maxWaitMs) {
      throw new Error("poll_timeout");
    }
    await new Promise((r) => setTimeout(r, intervalMs));
  }
}

/** by-hash JSON 提交（blob 须在服务端 uploads 中存在） */
export async function createJobByPdfHash(body: {
  sha256: string;
  rules_json?: string;
  ruleset_parameters?: Record<string, unknown>;
  prompt?: string;
}): Promise<CreateJobQueued> {
  const res = await fetch(`${BASE_URL}/v1/formal-review/jobs/by-hash`, {
    method: "POST",
    headers: { ...headers(), "Content-Type": "application/json" },
    body: JSON.stringify({
      sha256: body.sha256,
      ...(body.rules_json != null ? { rules_json: body.rules_json } : {}),
      ...(body.ruleset_parameters != null ? { ruleset_parameters: body.ruleset_parameters } : {}),
      ...(body.prompt != null ? { prompt: body.prompt } : {}),
    }),
  });
  const parsed = await parseJsonSafe(res);
  if (!res.ok) {
    throw new Error(`create_by_hash_failed: ${res.status} ${JSON.stringify(parsed)}`);
  }
  return parsed as CreateJobQueued;
}

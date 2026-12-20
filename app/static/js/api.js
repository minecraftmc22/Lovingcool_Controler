/* Lovingcool_Controler · API 封装:JSON / multipart 请求,把 FastAPI 的错误转成带中文说明的 ApiError */

export class ApiError extends Error {
  constructor(status, message, detail) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function describe(detail) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((e) => `${(e.loc || []).slice(1).join(".") || "?"}: ${e.msg}`)
      .join(";");
  }
  if (detail && typeof detail === "object") return detail.message || JSON.stringify(detail);
  return "请求失败";
}

async function request(path, { method = "GET", body, form } = {}) {
  const init = { method, headers: {} };
  if (form) {
    init.body = form;
  } else if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (e) {
    throw new ApiError(0, "无法连接到服务(程序是否还在运行?)");
  }
  const type = res.headers.get("content-type") || "";
  let data = null;
  if (type.includes("application/json")) {
    data = await res.json().catch(() => null);
  }
  if (!res.ok) {
    throw new ApiError(res.status, describe(data && data.detail), data && data.detail);
  }
  return data;
}

export const api = {
  get: (path) => request(path),
  post: (path, body) => request(path, { method: "POST", body }),
  put: (path, body) => request(path, { method: "PUT", body }),
  del: (path) => request(path, { method: "DELETE" }),
  form: (path, form) => request(path, { method: "POST", form }),
};

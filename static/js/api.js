/** Same-origin FastAPI HTTP client with bearer token, cookie support, and timeout handling */
const API = {
  tokenKey: "promosync_token",

  getToken() {
    return localStorage.getItem(this.tokenKey) || "";
  },

  setToken(token) {
    if (token) localStorage.setItem(this.tokenKey, token);
    else localStorage.removeItem(this.tokenKey);
  },

  async request(path, options = {}) {
    const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
    const token = this.getToken();
    if (token) headers["Authorization"] = `Bearer ${token}`;

    const timeoutMs = Number(options.timeoutMs || 15000);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);

    let res;
    try {
      res = await fetch(path, {
        credentials: "same-origin",
        ...options,
        headers,
        signal: controller.signal,
      });
    } catch (err) {
      clearTimeout(timer);
      if (err && err.name === "AbortError") {
        throw new Error(`Request timed out after ${Math.round(timeoutMs / 1000)}s. Please try again.`);
      }
      throw new Error("Network error: unable to reach the Aureva backend.");
    }
    clearTimeout(timer);

    const text = await res.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = { detail: text };
    }

    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      if (data && typeof data.detail === "string") {
        msg = data.detail;
      } else if (data && Array.isArray(data.detail) && data.detail.length > 0) {
        msg = data.detail.map((e) => e.msg || JSON.stringify(e)).join(" ");
      } else if (data && data.detail && data.detail.message) {
        msg = data.detail.message;
      } else if (data && data.message) {
        msg = data.message;
      }
      const err = new Error(msg);
      err.status = res.status;
      err.payload = data;
      throw err;
    }
    return data;
  },

  get(path, options = {}) {
    return this.request(path, { method: "GET", ...options });
  },
  post(path, body, options = {}) {
    return this.request(path, { method: "POST", body: JSON.stringify(body), ...options });
  },
  put(path, body, options = {}) {
    return this.request(path, { method: "PUT", body: JSON.stringify(body), ...options });
  },
  patch(path, body, options = {}) {
    return this.request(path, { method: "PATCH", body: JSON.stringify(body), ...options });
  },
};

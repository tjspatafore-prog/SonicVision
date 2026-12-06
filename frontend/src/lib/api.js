import axios from "axios";

const BACKEND_URL = (import.meta.env.VITE_BACKEND_URL || "").replace(/\/$/, "");
export const API = `${BACKEND_URL}/api`;
export const api = axios.create({ baseURL: API, withCredentials: true });

const BROWSER_KEYS_STORAGE = "sonicvision_api_keys";
const HEADER_MAP = {
  google: "X-Key-Google",
  openai: "X-Key-Openai",
  xai: "X-Key-Xai",
  anthropic: "X-Key-Anthropic",
  deepgram: "X-Key-Deepgram",
};

export function getStoredBrowserKeys() {
  try {
    const raw = localStorage.getItem(BROWSER_KEYS_STORAGE);
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

export function saveStoredBrowserKeys(partial) {
  const next = { ...getStoredBrowserKeys() };
  Object.entries(partial || {}).forEach(([k, v]) => {
    if (v === "") delete next[k];
    else if (typeof v === "string" && v.trim()) next[k] = v.trim();
  });
  try {
    localStorage.setItem(BROWSER_KEYS_STORAGE, JSON.stringify(next));
  } catch {
    // ignore storage quota issues
  }
  return next;
}

export function removeStoredBrowserKey(provider) {
  const next = { ...getStoredBrowserKeys() };
  delete next[provider];
  try {
    localStorage.setItem(BROWSER_KEYS_STORAGE, JSON.stringify(next));
  } catch {
    // ignore
  }
  return next;
}

api.interceptors.request.use((config) => {
  const stored = getStoredBrowserKeys();
  config.headers = config.headers || {};
  Object.entries(HEADER_MAP).forEach(([provider, headerName]) => {
    const val = stored[provider];
    if (val && typeof val === "string" && val.trim()) {
      config.headers[headerName] = val.trim();
    }
  });
  return config;
});

const DIRECT_UPLOAD_LIMIT = 3.5 * 1024 * 1024; // stay safely under Vercel's 4.5 MB limit
const CHUNK_SIZE = 3 * 1024 * 1024;

export const fileUrl = (projectId, filename) =>
  `${API}/files/${projectId}/${filename}`;

export const projectFileUrl = (project, filename) =>
  (project?.file_urls && project.file_urls[filename]) || fileUrl(project.id, filename);

export const audioUrl = (projectId) =>
  `${API}/projects/${projectId}/audio`;

export const downloadVideoUrl = (projectId) =>
  `${API}/projects/${projectId}/video`;

export const previewVideoUrl = (projectId) =>
  `${API}/projects/${projectId}/preview-video`;

export const downloadSrtUrl = (projectId) =>
  `${API}/projects/${projectId}/srt`;

export const teaserUrl = (projectId, ratio /* "9:16" | "1:1" */) =>
  `${API}/projects/${projectId}/teaser/${ratio.replace(":", "-")}`;

export const getHealth = () => api.get("/health").then((r) => r.data);
export const listProjects = () => api.get("/projects").then((r) => r.data);
export const getProject = (id) => api.get(`/projects/${id}`).then((r) => r.data);

export const createProject = (formData, onProgress) =>
  api
    .post("/projects", formData, {
      headers: { "Content-Type": "multipart/form-data" },
      onUploadProgress: (evt) => {
        if (onProgress && evt.total) {
          onProgress(Math.round((evt.loaded * 100) / evt.total));
        }
      },
    })
    .then((r) => r.data);

export async function createProjectWithUpload(file, fields, onProgress) {
  if (file.size <= DIRECT_UPLOAD_LIMIT) {
    const formData = new FormData();
    formData.append("audio", file);
    Object.entries(fields).forEach(([k, v]) => {
      if (v !== undefined && v !== null) {
        formData.append(k, String(v));
      }
    });
    return createProject(formData, onProgress);
  }

  // Chunked upload flow for larger files (> 3.5 MB)
  const { upload_id } = await api.post("/uploads/init").then((r) => r.data);
  const totalChunks = Math.ceil(file.size / CHUNK_SIZE);

  for (let i = 0; i < totalChunks; i++) {
    const start = i * CHUNK_SIZE;
    const end = Math.min(file.size, start + CHUNK_SIZE);
    const slice = file.slice(start, end);
    await api.put(`/uploads/${upload_id}/chunk/${i}`, slice, {
      headers: { "Content-Type": "application/octet-stream" },
      onUploadProgress: (evt) => {
        if (onProgress && evt.total) {
          const chunkFrac = evt.loaded / evt.total;
          const overall = Math.min(95, Math.round(((i + chunkFrac) / totalChunks) * 95));
          onProgress(overall);
        }
      },
    });
  }

  if (onProgress) onProgress(98);
  const proj = await api
    .post("/projects/from-upload", {
      upload_id,
      total_chunks: totalChunks,
      filename: file.name,
      ...fields,
    })
    .then((r) => r.data);
  if (onProgress) onProgress(100);
  return proj;
}

export const createProjectFromUrl = (body) =>
  api.post("/projects/from-url", body).then((r) => r.data);

export const deleteProject = (id) =>
  api.delete(`/projects/${id}`).then((r) => r.data);

// Step pipeline endpoints (serverless-safe & resumable)
export const runStepTranscribe = (projectId) =>
  api.post(`/projects/${projectId}/steps/transcribe`, null, { timeout: 180000 }).then((r) => r.data);

export const runStepGenerateImages = (projectId, batchSize = 4) =>
  api
    .post(`/projects/${projectId}/steps/generate-images`, null, {
      params: { batch_size: batchSize },
      timeout: 90000,
    })
    .then((r) => r.data);

export const runStepRender = (projectId) =>
  api.post(`/projects/${projectId}/steps/render`, null, { timeout: 180000 }).then((r) => r.data);

export const retryFailedScenes = (projectId) =>
  api.post(`/projects/${projectId}/scenes/retry-failed`).then((r) => r.data);

export const regenerateScene = (projectId, sceneIdx, imageIdx = 0) =>
  api
    .post(`/projects/${projectId}/scenes/${sceneIdx}/regenerate-image`, null, {
      params: { image_idx: imageIdx },
    })
    .then((r) => r.data);

export const updateOverlay = (projectId, overlay) =>
  api.put(`/projects/${projectId}/overlay`, overlay).then((r) => r.data);

export const triggerRender = (projectId) =>
  api.post(`/projects/${projectId}/render`).then((r) => r.data);

export const updateScene = (projectId, idx, body) =>
  api.patch(`/projects/${projectId}/scenes/${idx}`, body).then((r) => r.data);

export const cancelProject = (projectId) =>
  api.post(`/projects/${projectId}/cancel`).then((r) => r.data);

export const setBurnSubtitles = (projectId, on) =>
  api
    .put(`/projects/${projectId}/burn-subtitles`, { burn_subtitles: on })
    .then((r) => r.data);

export const triggerTeaser = (projectId) =>
  api.post(`/projects/${projectId}/teaser`).then((r) => r.data);

export const listFonts = () => api.get("/fonts").then((r) => r.data);
export const getProviders = () => api.get("/providers").then((r) => r.data);

// Auth & Account API Keys
export const getMe = () => api.get("/auth/me").then((r) => r.data);
export const registerAccount = (body) =>
  api.post("/auth/register", body).then((r) => r.data);
export const loginAccount = (body) =>
  api.post("/auth/login", body).then((r) => r.data);
export const logoutAccount = () =>
  api.post("/auth/logout").then((r) => r.data);

export const getAccountKeys = () =>
  api.get("/account/keys").then((r) => r.data);
export const saveAccountKeys = (keys) =>
  api.put("/account/keys", { keys }).then((r) => r.data);
export const deleteAccountKey = (provider) =>
  api.delete(`/account/keys/${provider}`).then((r) => r.data);
export const testAccountKey = (provider, apiKey) =>
  api
    .post("/account/keys/test", { provider, api_key: apiKey || null })
    .then((r) => r.data);
export const claimGuestProjects = () =>
  api.post("/account/claim-projects").then((r) => r.data);

// Public Direct API Keys Settings (no sign-in required)
export const getPublicKeys = () =>
  api.get("/settings/keys").then((r) => r.data);
export const savePublicKeys = (keys) =>
  api.put("/settings/keys", { keys }).then((r) => r.data);
export const deletePublicKey = (provider) =>
  api.delete(`/settings/keys/${provider}`).then((r) => r.data);
export const testPublicKey = (provider, apiKey) =>
  api
    .post("/settings/keys/test", { provider, api_key: apiKey || null })
    .then((r) => r.data);

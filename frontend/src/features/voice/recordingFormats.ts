export const recordingFormats = [
  { extension: "webm", mimeType: "audio/webm;codecs=opus" },
  { extension: "m4a", mimeType: "audio/mp4" },
  { extension: "ogg", mimeType: "audio/ogg;codecs=opus" },
  { extension: "webm", mimeType: "audio/webm" },
];

export function baseContentType(mimeType: string) {
  return mimeType.split(";", 1)[0].trim().toLowerCase();
}

export function extensionForMimeType(mimeType: string) {
  const contentType = baseContentType(mimeType);
  if (contentType === "audio/mp4" || contentType === "audio/x-m4a") return "m4a";
  if (contentType === "audio/ogg") return "ogg";
  if (contentType === "audio/mpeg" || contentType === "audio/mp3") return "mp3";
  if (contentType === "audio/wav" || contentType === "audio/x-wav") return "wav";
  return "webm";
}

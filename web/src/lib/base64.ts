/** A file's (or a recording's) bytes as base64, as the API takes them. */
export function base64Of(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).replace(/^data:[^,]*,/, ""));
    reader.onerror = () => reject(reader.error ?? new Error(`${file instanceof File ? file.name : "The recording"} couldn't be read.`));
    reader.readAsDataURL(file);
  });
}

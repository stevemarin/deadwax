// Shared by adding records (pages/Scan.tsx) and editing a record's photos.

/** Open the rear camera (must run inside a tap handler on iOS). */
export function takePhoto(onFile: (file: File) => void, library = false) {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = "image/*";
  if (!library) input.setAttribute("capture", "environment");
  input.onchange = () => {
    const f = input.files?.[0];
    if (f) onFile(f);
  };
  input.click();
}

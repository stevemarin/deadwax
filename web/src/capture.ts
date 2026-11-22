// Shared by adding records (pages/Scan.tsx) and editing a record's photos.

// The input waiting for a photo. It's kept in the page (hidden by the file-input rule in
// styles.css) and referenced here until the photo arrives: while the iOS camera is open
// Safari is in the background, and an input that's only a detached local could be
// dropped with its change event — the photo was taken and nothing happened. The library
// picker returns fast enough that it got away with it.
let waiting: HTMLInputElement | null = null;

/** Open the rear camera (must run inside a tap handler on iOS). */
export function takePhoto(onFile: (file: File) => void, library = false) {
  waiting?.remove();
  const input = document.createElement("input");
  input.type = "file";
  input.accept = "image/*";
  if (!library) input.setAttribute("capture", "environment");
  input.addEventListener("change", () => {
    const f = input.files?.[0];
    input.remove();
    if (waiting === input) waiting = null;
    if (f) onFile(f);
  });
  document.body.appendChild(input);
  waiting = input;
  input.click();
}

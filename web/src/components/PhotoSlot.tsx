import { useRef } from "react";
import { ROLE_HINTS, ROLE_LABELS, type Photo, type Role } from "../api";

export interface SlotState {
  progress?: number; // 0..1 while uploading
  error?: string;
  preview?: string; // local object URL shown while uploading
}

interface Props {
  role: Role;
  photo?: Photo;
  state?: SlotState;
  onFile: (role: Role, file: File) => void;
  onRemove?: (photo: Photo) => void;
}

/** One photo slot. Tapping opens the rear camera; "Library" picks an existing photo. */
export default function PhotoSlot({ role, photo, state, onFile, onRemove }: Props) {
  const camera = useRef<HTMLInputElement>(null);
  const library = useRef<HTMLInputElement>(null);
  const busy = state?.progress !== undefined;
  const src = state?.preview ?? photo?.thumb;

  const pick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = ""; // allow re-picking the same file
    if (f) onFile(role, f);
  };

  return (
    <div
      className={`slot ${src ? "filled" : ""} ${busy ? "busy" : ""}`}
      role="button"
      tabIndex={0}
      aria-label={`${ROLE_LABELS[role]}: ${src ? "retake" : "take photo"}`}
      onClick={() => !busy && camera.current?.click()}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && camera.current?.click()}
    >
      <input ref={camera} type="file" accept="image/*" capture="environment" onChange={pick} />
      <input ref={library} type="file" accept="image/*" onChange={pick} />

      {src ? (
        <>
          <img src={src} alt={ROLE_LABELS[role]} />
          <div className="caption">{ROLE_LABELS[role]}</div>
          {photo && onRemove && !busy && (
            <button
              className="remove"
              aria-label="Remove photo"
              onClick={(e) => {
                e.stopPropagation();
                onRemove(photo);
              }}
            >
              ✕
            </button>
          )}
        </>
      ) : (
        <>
          <div className="icon" aria-hidden>
            📷
          </div>
          <div className="name">{ROLE_LABELS[role]}</div>
          {ROLE_HINTS[role] && <div className="hint">{ROLE_HINTS[role]}</div>}
          <button
            className="library"
            onClick={(e) => {
              e.stopPropagation();
              library.current?.click();
            }}
          >
            Library
          </button>
        </>
      )}

      {busy && (
        <div
          className="progress"
          style={{ width: `${Math.round((state!.progress ?? 0) * 100)}%` }}
        />
      )}
      {state?.error && <div className="error">{state.error}</div>}
    </div>
  );
}

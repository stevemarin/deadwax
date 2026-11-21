import { useState } from "react";
import { api, isRunout, ROLE_LABELS, type Box, type CropKind, type Photo, type Role } from "../api";
import BoxEditor from "./BoxEditor";
import RunoutCheck from "./RunoutCheck";

const KINDS: { key: CropKind; label: string }[] = [
  { key: "cover", label: "Cover" },
  { key: "label", label: "Label" },
  { key: "other", label: "Other" },
];
const DEFAULT_BOX: Box = { x0: 0.05, y0: 0.05, x1: 0.95, y1: 0.95 };

/**
 * One photo, full screen: view it (cropped or whole), crop it, say which side a
 * runout or label is, or check a runout's etching. The original is always kept;
 * a crop is just how the photo is shown in your collection and the report.
 */
export default function PhotoViewer({
  photo,
  onPhoto,
  onClose,
}: {
  photo: Photo;
  onPhoto: (p: Photo) => void;
  onClose: () => void;
}) {
  const [mode, setMode] = useState<"view" | "crop" | "check">("view");
  const [whole, setWhole] = useState(false);
  const [box, setBox] = useState<Box>(photo.crop ?? DEFAULT_BOX);
  const [kind, setKind] = useState<CropKind>(
    photo.crop?.kind ?? (photo.role.startsWith("label") ? "label" : "cover"),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const act = async (fn: () => Promise<Photo>) => {
    setBusy(true);
    setError(null);
    try {
      onPhoto(await fn());
      setMode("view");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (mode === "check") return <RunoutCheck src={photo.url} onKeep={() => setMode("view")} />;

  const sides = isRunout(photo.role)
    ? (["runout_a", "runout_b", "runout_c", "runout_d", "runout_e", "runout_f"] as Role[])
    : photo.role.startsWith("label")
      ? (["label_a", "label_b", "label_c", "label_d", "label_e", "label_f"] as Role[])
      : null;

  return (
    <div className="sheet" role="dialog" aria-label={ROLE_LABELS[photo.role]}>
      <div className="sheet-body">
        <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
          <h3 style={{ margin: 0 }}>{ROLE_LABELS[photo.role]}</h3>
          <button className="btn ghost" onClick={onClose}>
            Close
          </button>
        </div>

        {mode === "crop" ? (
          <>
            <p className="muted small">
              Drag the corners to frame the {kind === "label" ? "label" : "sleeve"}. The original is
              kept; this is how the photo shows in your collection and report.
            </p>
            <BoxEditor
              src={photo.url}
              boxes={[{ ...box, round: kind === "label" }]}
              onChange={(b) => setBox(b[0])}
              selected={0}
              onSelect={() => {}}
            />
            <div className="segmented" role="radiogroup" aria-label="What's in the crop">
              {KINDS.map((k) => (
                <button
                  key={k.key}
                  role="radio"
                  aria-checked={kind === k.key}
                  onClick={() => setKind(k.key)}
                >
                  {k.label}
                </button>
              ))}
            </div>
            <div className="row sheet-actions">
              <button className="btn" onClick={() => setMode("view")} disabled={busy}>
                Cancel
              </button>
              <button
                className="btn primary"
                disabled={busy}
                onClick={() => act(() => api.setCrop(photo.id, box, kind))}
              >
                {busy ? "Saving…" : "Save crop"}
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="photo-view">
              <img src={whole ? photo.url : photo.display} alt={ROLE_LABELS[photo.role]} />
            </div>
            {photo.crop && (
              <p className="muted small">
                {photo.crop.source === "auto" ? "Cropped automatically. " : "Your crop. "}
                <button className="link-btn" onClick={() => setWhole((w) => !w)}>
                  {whole ? "Show crop" : "Show whole photo"}
                </button>
              </p>
            )}
            <div className="row">
              <button className="btn" onClick={() => setMode("crop")}>
                {photo.crop ? "Adjust crop" : "Crop"}
              </button>
              {photo.crop && (
                <button
                  className="btn ghost"
                  disabled={busy}
                  onClick={() => act(() => api.clearCrop(photo.id))}
                >
                  Use whole photo
                </button>
              )}
              {isRunout(photo.role) && (
                <button className="btn" onClick={() => setMode("check")}>
                  Check etching
                </button>
              )}
            </div>
            {sides && (
              <label className="field" style={{ marginTop: 12 }}>
                <span className="muted small">Which side is this?</span>
                <select
                  value={photo.role}
                  disabled={busy}
                  onChange={(e) => act(() => api.patchPhoto(photo.id, e.target.value as Role))}
                >
                  {sides.map((r) => (
                    <option key={r} value={r}>
                      {ROLE_LABELS[r]}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </>
        )}
        {error && <p className="err small">{error}</p>}
      </div>
    </div>
  );
}

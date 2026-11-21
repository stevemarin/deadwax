import { useEffect, useRef, useState } from "react";
import { enhanceInto, loadImage } from "../enhance";

/**
 * Full-screen check of a runout photo, enhanced so etching stands out. Shown right
 * after a runout is taken: "can you read it?" now saves a wasted identification
 * (and a trip back to the record) later.
 */
export default function RunoutCheck({
  src,
  onKeep,
  onRetake,
}: {
  src: string;
  onKeep: () => void;
  /** Omit to show the check without a retake option (e.g. viewing an old photo). */
  onRetake?: () => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  const [invert, setInvert] = useState(false);
  const [enhanced, setEnhanced] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    loadImage(src)
      .then((i) => live && setImg(i))
      .catch(() => live && setError("Couldn't open this photo."));
    return () => {
      live = false;
    };
  }, [src]);

  useEffect(() => {
    if (img && canvas.current && enhanced) enhanceInto(canvas.current, img, invert);
  }, [img, invert, enhanced]);

  return (
    <div className="sheet" role="dialog" aria-label="Check the runout photo">
      <div className="sheet-body">
        <h3>Can you read the etching?</h3>
        <p className="muted small">
          Enhanced to bring out the dead-wax text. If you can't make out the letters and numbers
          here, Claude probably can't either: retake with light from the side, low and close.
        </p>
        {error && <p className="err small">{error}</p>}
        {!img && !error && <div className="spinner" />}
        <div className="runout-view">
          {enhanced ? (
            <canvas ref={canvas} aria-label="Enhanced runout photo" />
          ) : (
            img && <img src={src} alt="Runout photo" />
          )}
        </div>
        <div className="row">
          <button className="chip" aria-pressed={enhanced} onClick={() => setEnhanced((e) => !e)}>
            {enhanced ? "Show original" : "Show enhanced"}
          </button>
          {enhanced && (
            <button className="chip" aria-pressed={invert} onClick={() => setInvert((v) => !v)}>
              Invert
            </button>
          )}
        </div>
        <div className="row sheet-actions">
          {onRetake && (
            <button className="btn" onClick={onRetake}>
              Retake
            </button>
          )}
          <button className="btn primary" onClick={onKeep}>
            {onRetake ? "Readable — keep it" : "Done"}
          </button>
        </div>
      </div>
    </div>
  );
}

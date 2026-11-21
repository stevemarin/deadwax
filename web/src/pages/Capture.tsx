import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ROLE_LABELS, type Item, type Photo, type Role } from "../api";
import PhotoSlot, { type SlotState } from "../components/PhotoSlot";

const BASE_ROLES: Role[] = ["front", "back", "label_a", "label_b"];
// Extra single-photo slots offered as chips (double/triple albums, inner sleeves).
const EXTRA_ROLES: Role[] = ["label_c", "label_d", "label_e", "label_f"];
// Roles that can hold several photos (runout: several light angles).
const MULTI_ROLES: Role[] = ["gatefold", "runout", "other"];

/**
 * Guided photo capture for one record. On /add there's no item yet: it's
 * created when the first photo is taken, so abandoned visits leave nothing behind.
 */
export default function Capture() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [item, setItem] = useState<Item | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [slots, setSlots] = useState<Record<string, SlotState>>({});
  const [extra, setExtra] = useState<Role[]>([]);
  const creating = useRef<Promise<Item> | null>(null);

  useEffect(() => {
    if (!id) {
      setItem(null);
      return;
    }
    api
      .getItem(id)
      .then((it) => {
        setItem(it);
        // reveal extra slots that already have photos
        setExtra(EXTRA_ROLES.filter((r) => it.photos.some((p) => p.role === r)));
      })
      .catch((e) => setError(e.message));
  }, [id]);

  const ensureItem = async (): Promise<Item> => {
    if (item) return item;
    // Don't change the URL here: /add and /items/:id/capture are different routes,
    // so navigating would remount this page mid-upload. The draft is in the
    // collection either way.
    creating.current ??= api.createItem();
    const it = await creating.current;
    setItem((cur) => cur ?? it);
    return it;
  };

  // Multi-role uploads get a unique slot key so several can be in flight.
  const upload = async (role: Role, file: File, key: string = role) => {
    const preview = URL.createObjectURL(file);
    setSlots((s) => ({ ...s, [key]: { progress: 0, preview } }));
    try {
      const it = await ensureItem();
      const photo = await api.uploadPhoto(it.id, role, file, (p) =>
        setSlots((s) => ({ ...s, [key]: { ...s[key], progress: p } })),
      );
      setItem(
        (cur) =>
          cur && {
            ...cur,
            photos: [
              ...cur.photos.filter((p) => MULTI_ROLES.includes(role) || p.role !== role),
              photo,
            ],
          },
      );
      setSlots((s) => {
        const { [key]: _, ...rest } = s;
        return rest;
      });
    } catch (e) {
      setSlots((s) => ({ ...s, [key]: { error: (e as Error).message } }));
    } finally {
      URL.revokeObjectURL(preview);
    }
  };

  const remove = async (photo: Photo) => {
    await api.deletePhoto(photo.id);
    setItem((cur) => cur && { ...cur, photos: cur.photos.filter((p) => p.id !== photo.id) });
  };

  const photoFor = (role: Role) => item?.photos.find((p) => p.role === role);
  const multiPhotos = item?.photos.filter((p) => MULTI_ROLES.includes(p.role)) ?? [];
  const pendingMulti = Object.entries(slots).filter(([k]) => k.includes(":"));
  const uploading = Object.values(slots).some((s) => s.progress !== undefined);
  const count = item?.photos.length ?? 0;

  const addMulti = (role: Role) => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "image/*";
    input.setAttribute("capture", "environment");
    input.onchange = () => {
      const f = input.files?.[0];
      if (f) upload(role, f, `${role}:${Date.now()}`);
    };
    input.click();
  };

  if (error)
    return (
      <div className="page">
        <p className="err">{error}</p>
        <Link to="/">Back</Link>
      </div>
    );

  return (
    <div className="page">
      <header className="topbar">
        <Link to={item && count ? `/items/${item.id}` : "/"} className="back" aria-label="Back">
          ‹
        </Link>
        <h2>{item?.title ?? "Photograph a record"}</h2>
      </header>
      <p className="muted small" style={{ marginTop: 0 }}>
        Tap a slot to use the camera. Front, back and both labels give the best match.
      </p>

      <div className="slots">
        {[...BASE_ROLES, ...extra].map((role) => (
          <PhotoSlot
            key={role}
            role={role}
            photo={photoFor(role)}
            state={slots[role]}
            onFile={upload}
            onRemove={remove}
          />
        ))}
        {multiPhotos.map((p) => (
          <PhotoSlot key={p.id} role={p.role} photo={p} onFile={() => {}} onRemove={remove} />
        ))}
        {pendingMulti.map(([k, s]) => (
          <PhotoSlot key={k} role={k.split(":")[0] as Role} state={s} onFile={() => {}} />
        ))}
      </div>

      <div className="add-more">
        {EXTRA_ROLES.filter((r) => !extra.includes(r))
          .slice(0, 2)
          .map((r) => (
            <button key={r} className="chip" onClick={() => setExtra((e) => [...e, r])}>
              ＋ {ROLE_LABELS[r]}
            </button>
          ))}
        {MULTI_ROLES.map((r) => (
          <button key={r} className="chip" onClick={() => addMulti(r)}>
            ＋ {ROLE_LABELS[r]}
          </button>
        ))}
      </div>

      <div className="bottom-bar">
        <button
          className="btn primary block"
          disabled={!item || count === 0 || uploading}
          onClick={() => item && navigate(`/items/${item.id}`)}
        >
          {uploading
            ? "Uploading…"
            : count
              ? `Identify (${count} photo${count === 1 ? "" : "s"})`
              : "Take at least one photo"}
        </button>
      </div>
    </div>
  );
}

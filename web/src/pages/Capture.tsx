import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ROLE_LABELS, type Item, type Photo, type Role } from "../api";
import { takePhoto } from "../capture";
import PhotoSlot, { type SlotState } from "../components/PhotoSlot";

const BASE_ROLES: Role[] = ["front", "back", "label_a", "label_b"];
// Double / triple albums: each extra disc adds two label sides.
const EXTRA_SIDES: [Role, Role][] = [
  ["label_c", "label_d"],
  ["label_e", "label_f"],
];
// Roles that can hold several photos.
const MULTI_ROLES: Role[] = ["gatefold", "inner", "insert", "other"];

/**
 * A record's photos: covers, labels, extras. (Adding records is pages/Scan.tsx;
 * runouts are typed on the record page, not photographed.) Photos with roles not
 * offered here — e.g. runout photos from before — still show, so they can go.
 */
export default function Capture() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [item, setItem] = useState<Item | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [slots, setSlots] = useState<Record<string, SlotState>>({});
  const [discs, setDiscs] = useState(1);

  useEffect(() => {
    if (!id) return;
    api
      .getItem(id)
      .then((it) => {
        setItem(it);
        let used = 1;
        EXTRA_SIDES.forEach((roles, i) => {
          if (it.photos.some((p) => roles.includes(p.role))) used = i + 2;
        });
        setDiscs(used);
      })
      .catch((e) => setError(e.message));
  }, [id]);

  // Multi-role uploads get a unique slot key so several can be in flight.
  const upload = async (role: Role, file: File, key: string = role) => {
    if (!item) return;
    const preview = URL.createObjectURL(file);
    setSlots((s) => ({ ...s, [key]: { progress: 0, preview } }));
    try {
      const photo = await api.uploadPhoto(item.id, role, file, (p) =>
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
  const addMulti = (role: Role) => takePhoto((f) => upload(role, f, `${role}:${Date.now()}`));

  const remove = async (photo: Photo) => {
    await api.deletePhoto(photo.id);
    setItem((cur) => cur && { ...cur, photos: cur.photos.filter((p) => p.id !== photo.id) });
  };

  if (error)
    return (
      <div className="page">
        <p className="err">{error}</p>
        <Link to="/">Back</Link>
      </div>
    );
  if (!item)
    return (
      <div className="page">
        <div className="spinner" />
      </div>
    );

  const slotRoles = [...BASE_ROLES, ...EXTRA_SIDES.slice(0, discs - 1).flat()];
  const photoFor = (role: Role) => item.photos.find((p) => p.role === role);
  // multi-role photos, and any role not offered as a slot (old runout photos)
  const others = item.photos.filter((p) => !slotRoles.includes(p.role));
  const pending = Object.entries(slots).filter(([k]) => k.includes(":"));
  const uploading = Object.values(slots).some((s) => s.progress !== undefined);

  return (
    <div className="page">
      <header className="topbar">
        <Link to={`/items/${item.id}`} className="back" aria-label="Back to the record">
          ‹
        </Link>
        <h2>{item.title ?? "Photos"}</h2>
      </header>
      <p className="muted small" style={{ marginTop: 0 }}>
        Tap a slot to use the camera. Front, back and both labels give the best match.
      </p>

      <div className="slots">
        {slotRoles.map((role) => (
          <PhotoSlot
            key={role}
            role={role}
            photo={photoFor(role)}
            state={slots[role]}
            onFile={upload}
            onRemove={remove}
          />
        ))}
        {others.map((p) => (
          <PhotoSlot key={p.id} role={p.role} photo={p} onFile={() => {}} onRemove={remove} />
        ))}
        {pending.map(([k, s]) => (
          <PhotoSlot key={k} role={k.split(":")[0] as Role} state={s} onFile={() => {}} />
        ))}
      </div>

      <div className="add-more">
        {discs <= EXTRA_SIDES.length && (
          <button className="chip" onClick={() => setDiscs((d) => d + 1)}>
            ＋ Disc {discs + 1} labels
          </button>
        )}
        {MULTI_ROLES.map((r) => (
          <button key={r} className="chip" onClick={() => addMulti(r)}>
            ＋ {ROLE_LABELS[r]}
          </button>
        ))}
      </div>

      <div className="bottom-bar">
        <button
          className="btn primary block"
          disabled={uploading}
          onClick={() => navigate(`/items/${item.id}`, { state: { autoIdentify: true } })}
        >
          {uploading ? "Uploading…" : "Done"}
        </button>
      </div>
    </div>
  );
}

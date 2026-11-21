# To do (needs you)

Things only you can do: accounts, legal reading, testing on the phone. Tick them off
here; details are in docs/ROADMAP.md.

## Discogs import (built; needs these to work for real)

- [ ] **Register a Discogs app** at <https://www.discogs.com/settings/developers>.
      Callback URL: `<your app's address>/api/discogs/callback`. Put the key and secret
      in `.env` as `DISCOGS_CONSUMER_KEY=` and `DISCOGS_CONSUMER_SECRET=`, then restart.
- [ ] **Read the Discogs API Terms of Use** (discogs.com refuses automated reading, so
      nobody has checked them yet): commercial use, storing data, required attribution.
      On the first real import, also confirm folder 0 brings in the whole collection.
- [ ] **Test connecting from the iPhone home-screen app**: the trip to discogs.com and
      back may open in Safari instead of returning to the app (Safari and the app keep
      separate sign-ins).

## Also waiting on you

- [ ] **Privacy policy placeholders** (`web/src/pages/Privacy.tsx`): operator name,
      contact email, hosting provider and region. Have it reviewed before anyone else
      uses Crate.
- [ ] **Pick an email service** for sign-in emails (Resend, Postmark, …) before
      inviting anyone; until then codes only appear in the server log.

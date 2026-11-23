# To do (needs you)

Things only you can do: accounts, legal reading, testing on the phone. Tick them off
here; details are in docs/ROADMAP.md.

## First (from the 2026-11-20 review — see docs/review-2026-11-20.md)

- [ ] **Scan 50–100 of your own records** (group photos, typed runouts) and note every
      record it got wrong or couldn't decide. This validates the whole product and feeds
      the evaluation set and the per-record cost numbers.
- [ ] **Push the code to a private remote** (GitHub/GitLab). Today it exists only on this
      machine.
- [ ] **Set up backups** of `data/collection.sqlite`, `data/photos/` and `data/secret.key`
      (without the key, stored Discogs tokens can't be decrypted).
- [ ] **Pick a host and region.** The privacy policy placeholders and the email service's
      sending domain both depend on it.
- [ ] **Read Anthropic's commercial terms** (alongside the Discogs ones below).
- [ ] **Line up a few outside testers** (collectors) for the question flow, before billing.

## Discogs import (built; needs these to work for real)

- [ ] **Register a Discogs app** at <https://www.discogs.com/settings/developers>.
      Callback URL: `<your app's address>/api/discogs/callback`. Put the key and secret
      in `.env` as `DISCOGS_CONSUMER_KEY=` and `DISCOGS_CONSUMER_SECRET=`, then restart.
- [ ] **Read the Discogs API Terms of Use** (discogs.com refuses automated reading, so
      nobody has checked them yet): commercial use, storing data, required attribution.
      On the first real import, also confirm folder 0 brings in the whole collection.
- [ ] **Test connecting from the iPhone home-screen app**: the trip to discogs.com and
      back may open in Safari instead of returning to the app (Safari and the app keep
      separate sign-ins). Likely outcome; the fallback would be finishing in Safari while
      the app polls the link status, like the email code.

## Also waiting on you

- [ ] **Privacy policy placeholders** (`web/src/pages/Privacy.tsx`): operator name,
      contact email, hosting provider and region. Have it reviewed before anyone else
      uses Deadwax.
- [ ] **Pick an email service** for sign-in emails (Resend, Postmark, …) before
      inviting anyone; until then codes only appear in the server log.

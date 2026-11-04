# Installing Flinch (shadow mode)

Flinch watches how sessions in your game behave and tells you how much of your traffic looks automated: scripts, bots and AI agents posing as players. In shadow mode it only observes. Players see nothing, and nothing is blocked or challenged.

## 1. Paste the tag

Add this to every page where people play, inside `<head>` or just before `</body>`:

```html
<script src="https://cdn.flinchhq.dev/v0/flinch.js" data-key="pk_YOUR_PUBLIC_KEY" async></script>
```

That's it. The script loads without slowing your page (`async`), is about 3 KB compressed, has no dependencies and sends small batches every 2 seconds in the background.

Optional settings, as extra attributes on the same tag:

| Attribute | What it does |
|---|---|
| `data-consent="required"` | Records nothing until your page calls `Flinch.consent()`, for example after a player accepts your consent banner. `Flinch.stop()` turns it off again. |
| `data-env="lobby"` | A short name for the page or game mode, so results can be split by it. |

If your site uses a Content Security Policy, allow `https://cdn.flinchhq.dev` in `script-src` and `https://api.flinchhq.dev` in `connect-src`.

## 2. Your keys

You get two keys:

- **Public key (`pk_...`)**: goes in the tag. It can only send data, and browsers can only use it from the website addresses you registered with us. It's fine for it to be visible in your page. (A program outside a browser could still send made-up data with it; we treat that like any other suspicious traffic.)
- **Secret key (`sk_...`)**: reads your results. Keep it on your servers and never put it in a web page. If it leaks, tell us and we'll replace both keys.

## What Flinch collects

| We record | Why |
|---|---|
| Pointer and touch movement, and taps or clicks (position and timing) | Hands move in curves and wobble; scripts jump or glide in straight lines |
| Key timing, as a coarse type only: letter, digit, space, enter, backspace or other | Typing rhythm, without knowing what was typed |
| Scrolling, focus, and when the page is hidden or shown | Gaps and pauses in a session |
| Window size | To make sense of pointer positions |
| Four browser flags that automation tools often leave on | The cheapest bots announce themselves |
| A random session id, new on every page load | To group one visit's events together |
| The connecting IP address, stored only as a salted one-way hash | To spot many sessions from one source, without keeping the address |

## What Flinch never collects

- Which keys were pressed, or anything a player types
- Anything at all from password fields, one-time-code fields or card fields
- Page content, chat, names, account ids, emails or any other identity data
- Cookies, local storage or any identifier that lasts beyond the page load. Flinch can't follow a player from one visit to the next.

Flinch classifies sessions, not people. Every result is a score with plain-English reasons, meant for review. Flinch never bans anyone.

## Player choices

- If a player's browser sends **Do Not Track** or **Global Privacy Control**, Flinch records and sends nothing for that player, even if your page calls `Flinch.consent()`.
- With `data-consent="required"`, nothing is recorded until your page calls `Flinch.consent()`.

## How long we keep data

- **Raw events** (the movements and timings above): deleted 7 days after the session.
- **Session summaries** (the measurements, score and reasons, with no raw events): deleted after 90 days.
- **During an audit**: for the sessions shown as examples in your report, a simplified pointer path (at most 300 points) is kept until the audit closes, then deleted.

## Your part

- **Tell your players.** Mention in your privacy policy that you use a fraud and bot detection service that analyzes how sessions interact with the game. We can suggest wording.
- **Data processing agreement.** We process this data on your behalf. We'll sign a data processing agreement with you before the tag goes live.
- **Games for children.** This version is not for games directed at children under 13 until we've reviewed it together with your counsel.

## Removing Flinch

1. Delete the script tag from your pages. Recording stops on the next page load.
2. Email aadit@flinchhq.dev to delete your data and keys. We'll confirm when it's done.

Questions: aadit@flinchhq.dev

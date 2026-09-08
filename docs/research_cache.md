# Cached research

Every answer the Analysis page's Ask Claude panel produces is kept, keyed by
ticker, and fed back into the next question about that name.

The problem it solves is mundane: the Claude CLI session is torn down after a
few idle minutes and every browser reload starts a fresh conversation, so work
done on Monday was simply gone by Tuesday. Asking "is big money accumulating
in ZIP?" a second time re-derived the whole thing from scratch.

## The one distinction the whole design turns on

**A cached note is past reasoning, not a measurement.** "ZIP is distributing,
price 2.34" was true of the day it was written and may be nonsense a month
later. Three things follow, and each is enforced somewhere:

* Every row stores **the price at the time**, and the prompt block reports how
  far price has moved since. A read drawn 30% ago is about a different
  situation, and nothing else in the context would say so.
* The block is placed **last in the research context**, after every
  measurement. The model reads what is true now, then what it concluded
  before, so a note the data has overtaken is obvious rather than
  authoritative.
* The research prompt says it outright: the measured blocks win wherever the
  two disagree, and "the earlier read no longer applies, because X changed" is
  usually the most interesting thing there is to say.

## What is and is not saved

Saved: research-mode answers, with a ticker, that completed.

Not saved, each for its own reason:

* **Chart-panel answers.** A question about the candles on screen is a
  different kind of question and does not accumulate.
* **Answers with no ticker.** Nothing could ever retrieve them.
* **Turns that errored.** This is the important one — a half-streamed answer
  stored as research would be fed back into every later question about the
  name. The route accumulates text as it streams and discards the lot if an
  error event arrives.

A storage failure never fails the request. The answer has already streamed to
the user; losing the cache write is a footnote.

## Choosing what rides along

`for_context` takes pinned notes first, then the most recent, up to
`CONTEXT_NOTE_LIMIT` (6), and returns them oldest-first so they read as a
story. Answers are stored whole and truncated to `CONTEXT_ANSWER_CHARS` (700)
only on the way into a prompt — the research prompt tells Claude to lead with
the answer, so the head of the text is the conclusion and cutting from the
front keeps the part worth keeping.

**Pin** exists because a run of six quick questions would otherwise evict the
one conclusion that mattered. **Delete** exists because a wrong conclusion that
keeps being fed back into the context is worse than no cache at all — that is
the failure mode of this whole feature, and there has to be a way out of it.

## Surfaces

- **Cached research panel** on the Analysis page (`ResearchNotes.tsx`),
  collapsed by default, showing each note's age and the price it was asked at,
  with pin, delete, and clear-all. It reloads when a turn finishes, so a new
  answer appears without a page refresh.
- `GET/PATCH/DELETE /api/claude/research-notes` for listing and curation.

Storage is `dashboard_api/data/research_notes.db`, gitignored with every other
`*.db` in this repo.

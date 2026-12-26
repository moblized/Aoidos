# Voice engines

Compared on 26 December 2026. Prices and rankings change, so check them again
before you rely on them.

The goal is the most realistic voice that is free or costs little. Quality is
the engine's Elo score on the [Artificial Analysis Speech Arena][arena], where
people pick the better of two clips without knowing which engine made them. The
clips are short, so the score says little about hours of narration.

The last column is a guess at one novel: 500,000 characters, about 90,000 words
and 9 hours of audio. The storyteller voices read more slowly, so a novel takes
them 10 to 11 hours and costs about $8 to $10 with Gemini Flash, or $17 to $19
from 1 January 2027.

| Engine | Runs | Elo | License or terms | Listed price | One novel |
| --- | --- | --- | --- | --- | --- |
| Voxtral 3.1 | hosted | 1348 | paid API | [$13 per million characters][mistral] | $6.50 |
| Eleven v4 Turbo | hosted | 1344 | see below | [$40 per million characters][eleven] | $20 |
| Eleven v4 | hosted | 1342 | see below | [$80 per million characters][eleven] | $40 |
| Gemini 3.8 Flash TTS | hosted | 1288 | free tier or paid API | [$9 per million audio tokens][gemini], $18 from 1 January 2027 | $7.50, then $15 |
| Fish Audio Drama 3 | GPU, about 48 GB | 1281 | [own license][fish], free under $500,000 a year | $15 per million characters hosted | $7.50 hosted |
| Gemini 3.8 Flash-Lite TTS | hosted | 1270 | free tier or paid API | [$6 per million audio tokens][gemini], $12 from 1 January 2027 | $5, then $10 |
| Breeze TTS 2 | GPU, 12 GB | 1234 | [non-commercial only][breeze] | free to run | $0 |
| **Phonon 31M** | this computer | 1105 | [Apache 2.0][phonon] | free | $0 |
| **Kokoro 82M** | this computer | 1060 | Apache 2.0 | free | $0 |

- **ElevenLabs** gives 10,000 free credits a month. At one credit per character
  that is less than chapter 1 of *Alice in Wonderland* (11,485 characters).
  [Free output can't be used commercially][eleven-terms] and needs
  "elevenlabs.io" in the title if you publish it.
- **Gemini's** audio tokens are 25 per second of speech. Google uses text sent
  through the free tier to improve its products, and the free tier limits
  requests per day. A paid account on Google's Tier 1 was stopped at 100 Flash
  requests a day, about 300,000 characters at the size this tool sends.
  Flash-Lite is counted separately.
- OpenAI marks its `tts-1` and `gpt-4o-mini-tts` models as deprecated, so they
  are left out.

## Choice

Gemini 3.8 Flash is the default. It scores close to ElevenLabs at a fraction of
the price. Phonon takes over when Gemini can't be used: it is the highest-ranked
engine here that runs on an ordinary computer without a graphics card, and its
license allows commercial use.

## Measured

"Glaucus and Scylla" from Bulfinch's *The Age of Fable* (1,151 words), on 4 cores
of a 2.3 GHz Intel Xeon. The two ran at the same time, so each is faster alone.

| Engine, voice | Audio | Time | Words a minute | Word check | Word check at 1.5x |
| --- | --- | --- | --- | --- | --- |
| Gemini Flash, Charon | 7.0 min | 109 s | 165 | 4.2% differ | 4.4% differ |
| Phonon, Preston | 7.4 min | 64 s | 156 | 3.6% differ | 5.0% differ |

"Latona and the Rustics" from the same book (799 words), three at the same time:

| Engine, voice | Audio | Words a minute | Word check | Word check at 1.5x |
| --- | --- | --- | --- | --- |
| Gemini Flash, storyteller-12 | 5.4 min | 147 | 2.5% differ | 3.3% differ |
| Gemini Flash, storyteller-9 | 5.7 min | 140 | 2.9% differ | 3.3% differ |
| Phonon, Old Mortlake | 6.7 min | 119 | 4.6% differ | 5.1% differ |

The word check transcribes the audio with speech recognition (faster-whisper,
`base.en`) and compares it with the text. It counts the recogniser's own errors
and spelling differences too, so use it to compare engines, not as a count of
misread words. It says nothing about realism. For that, listen.

## What the tests changed

- **Skipped passages:** Gemini left out whole paragraphs in some tests. With blank
  lines between two paragraphs, 5 of 8 readings were complete. With single line
  breaks or spaces, all 8 were. A longer test also repeated an 82-word passage.
  The tool uses single line breaks and checks every reading.
- **Style:** Gemini read an instruction such as "read as a warm narrator" aloud
  when it was part of the text, so the tool sends it separately.
- **Pace:** at its own pace of about 210 words a minute, Phonon had 3.4% of words
  misheard at 1.5x. Slowed to about 175, it had 0.9%.

[arena]: https://artificialanalysis.ai/text-to-speech/leaderboard
[eleven]: https://elevenlabs.io/pricing/api
[eleven-terms]: https://elevenlabs.io/docs/help-center/legal/can-i-publish-the-content-i-generate-on-the-platform
[gemini]: https://aistudio.google.com/docs/pricing
[mistral]: https://docs.mistral.ai/inference/pricing
[fish]: https://www.oflight.co.jp/en/columns/fish-audio-drama-3-requirements-license-guide-2026
[breeze]: https://wavespeed.ai/blog/commercial-compliance/breeze-tts-2-review/
[phonon]: https://huggingface.co/gradium/phonon-31m-en

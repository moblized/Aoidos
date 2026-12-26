# Voice engines

Compared on 26 December 2026. Prices and rankings change, so check them again
before you rely on them.

The goal is the most realistic voice that is free or costs little. Quality is
the engine's Elo score on the [Artificial Analysis Speech Arena][arena], where
people pick the better of two clips without knowing which engine made them. The
clips are short, so the score says little about hours of narration.

The last column is a guess at one novel: 500,000 characters, about 90,000 words
and 7.5 hours of audio.

| Engine | Runs | Elo | License or terms | Listed price | One novel |
| --- | --- | --- | --- | --- | --- |
| Voxtral 3.1 | hosted | 1348 | paid API | [$13 per million characters][mistral] | $6.50 |
| Eleven v4 Turbo | hosted | 1344 | see below | [$40 per million characters][eleven] | $20 |
| Eleven v4 | hosted | 1342 | see below | [$80 per million characters][eleven] | $40 |
| Gemini 3.8 Flash TTS | hosted | 1288 | free tier or paid API | [$9 per million audio tokens][gemini], $18 from 1 January 2027 | $6, then $12 |
| Fish Audio Drama 3 | GPU, about 48 GB | 1281 | [own license][fish], free under $500,000 a year | $15 per million characters hosted | $7.50 hosted |
| Gemini 3.8 Flash-Lite TTS | hosted | 1270 | free tier or paid API | [$6 per million audio tokens][gemini], $12 from 1 January 2027 | $4, then $8 |
| Breeze TTS 2 | GPU, 12 GB | 1234 | [non-commercial only][breeze] | free to run | $0 |
| **Phonon 31M** | this computer | 1105 | [Apache 2.0][phonon] | free | $0 |
| **Kokoro 82M** | this computer | 1060 | Apache 2.0 | free | $0 |

- **ElevenLabs** gives 10,000 free credits a month. At one credit per character
  that is less than chapter 1 of *Alice in Wonderland* (11,485 characters).
  [Free output can't be used commercially][eleven-terms] and needs
  "elevenlabs.io" in the title if you publish it.
- **Gemini's** audio tokens are 25 per second of speech. Google uses text sent
  through the free tier to improve its products, and the free tier limits
  requests per day. The limit was not measured.
- OpenAI marks its `tts-1` and `gpt-4o-mini-tts` models as deprecated, so they
  are left out.

## Choice for the first version

Phonon is the default: it is the highest-ranked engine in this table that runs
on an ordinary computer without a graphics card or an API key, and its license
allows commercial use. It reads English only. Kokoro is the alternative.

Neither matches ElevenLabs. Of the hosted engines here, Gemini 3.8 Flash-Lite
costs least and scores close to it, so it is the one to try next.

## Measured

Chapter 1 of *Alice in Wonderland* (2,146 words, 11,485 characters), on 4 cores
of a 2.3 GHz Intel Xeon without a graphics card:

| Engine, voice | Audio | Time | Speed | Word check | Cost |
| --- | --- | --- | --- | --- | --- |
| Phonon, Bryony | 10.3 min | 70 s | 8.8 times real time | 3.3% differ | $0 |
| Kokoro, af_heart | 10.8 min | 139 s | 4.6 times real time | 1.7% differ | $0 |

Speed varied between runs: from 7.4 to 8.8 for Phonon and from 3.3 to 4.6 for
Kokoro. At these speeds a novel of 7.5 hours takes about an hour with Phonon and
about two with Kokoro.

The word check transcribes the audio with speech recognition (faster-whisper,
`base.en`) and compares it with the text. It counts the recogniser's own errors
and spelling differences such as "centre" and "center" too, so use it to compare
engines, not as a count of misread words. It says nothing about realism. For
that, listen.

[arena]: https://artificialanalysis.ai/text-to-speech/leaderboard
[eleven]: https://elevenlabs.io/pricing/api
[eleven-terms]: https://elevenlabs.io/docs/help-center/legal/can-i-publish-the-content-i-generate-on-the-platform
[gemini]: https://aistudio.google.com/docs/pricing
[mistral]: https://docs.mistral.ai/inference/pricing
[fish]: https://www.oflight.co.jp/en/columns/fish-audio-drama-3-requirements-license-guide-2026
[breeze]: https://wavespeed.ai/blog/commercial-compliance/breeze-tts-2-review/
[phonon]: https://huggingface.co/gradium/phonon-31m-en

# Lossless masters

**Lossless masters** is on **Check drive**, under **Gig**. It writes WAV or AIFF copies of FLAC and other lossless masters onto a gig or backup stick. Cues, the beatgrid, colours, and a crate go with the copy. The masters stay in the library.

Example data. Friday holds one FLAC. The stick is a gig drive. Review lists `Music/lossless/one-grid-7.wav`. Write copies puts that WAV on the stick and a crate named Friday. The FLAC on the laptop is the same file afterwards.

```mermaid
flowchart LR
  master["Read the master"] --> copy["Write a WAV or AIFF copy"]
  copy --> check["Check the beatgrid"]
  check --> stick["Publish on the stick"]
```

An archive drive is refused and left as it was. Serato DJ and rekordbox must be quit. A beatgrid that moved, or cue points that do not match, puts the stick files back. **Won't play** stays a read-only scan.

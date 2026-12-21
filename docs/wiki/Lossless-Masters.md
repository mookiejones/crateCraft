# Lossless masters

**Lossless masters** is on **Check drive**, under **Gig**. It writes WAV or AIFF copies of FLAC and other lossless masters onto a gig or backup stick. Cues, the beatgrid, colours, and a crate go with the copy. The masters stay in the library. An AIFF copy of a WAV master also carries the library key. The WAV master is not rewritten.

Example data. Friday holds one FLAC. The stick is a gig drive. Review lists `Music/lossless/one-grid-7.wav`. Write copies puts that WAV on the stick and a crate named Friday. The FLAC on the laptop is the same file afterwards.

```mermaid
flowchart LR
  master["Read the master"] --> copy["Write a WAV or AIFF copy"]
  copy --> check["Check the beatgrid"]
  check --> stick["Publish on the stick"]
```

An archive drive is refused and left as it was. Serato DJ and rekordbox must be quit. A beatgrid that moved, cue points that do not match, or a copy that does not read back, puts the stick files back. A file this copy cannot read, such as a 24-bit AIFF when WAV is chosen, is named in Review and left out. **Won't play** stays a read-only scan.

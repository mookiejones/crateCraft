# Loudness flags

**Gig › Ready**, with a crate selected, lists tracks whose loudness is far from the rest of that crate. A quiet edit in a crate of loud masters, or one hot track among quiet ones, shows up before the gig instead of on the decks.

1. Select a crate in Crates.
2. Open **Gig › Ready**.
3. Under **Loudness in this crate**, click **Measure loudness** the first time.

A track 6 LU or more quieter or louder than the crate's middle value is listed, with its loudness and how far off it is. It also adds one soft line to **Holding it back**: 1 point per track, at most 4. It never makes the crate **Not ready** on its own.

Nothing is flagged until a value exists. A crate with no measurements yet does not fail and does not drop the score. A crate needs three measured tracks before anything is compared, and when half the crate or more sits far from the middle, nothing is flagged.

The values are measured on this computer and kept in `loudness-cache.json` beside crateCraft's settings. A file is measured again only when it changes. The audio files, Serato, and the stick are not changed.

Structure flags, such as a long intro in a crate of cold opens, need section analysis. That is not built yet, and the block says so.

`python3 gig_check.py --crate ID --loudness` prints the same block.

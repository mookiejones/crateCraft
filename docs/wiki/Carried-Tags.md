# Carried tags

**Carried tags** is under **Health**. It fills a blank BPM, key, or cue list from a rekordbox collection. Checking the list writes nothing.

```mermaid
flowchart TD
  open["Health, then Carried tags"] --> read["Match path, then path tail, then artist + title + length"]
  read --> blank["Blank BPM, key, or cues"]
  read --> kept["A value Serato already has stays"]
  blank --> plan["Apply shows the plan"]
  plan --> confirm["Confirm apply"]
  confirm --> filled["filled from the collection, with the match method"]
  filled --> restore["Restore puts back only those filled values"]
```

Example data.

| Track | Match | Filled |
| --- | --- | --- |
| Ada — Night Drive | path | BPM 128, key 8A |

Name the rekordbox collection XML in your user folder, then **Check again**. A path match is tried first, then the path tail, then artist + title + length. The report says **filled from** the collection and names the method.

A weak artist + title + length match is labelled. It is not applied unless **Include weak matches** is on and that row is included.

**Apply fills** shows the plan. Nothing is written until **Confirm apply**. Quit Serato and rekordbox first. A BPM, key, or cue list Serato already has stays. A WAV file is not given cues. The report says those cues were left alone, and the file stays as it was.

A later apply on the same track keeps the earlier filled BPM, key, or cues on the record.

**Restore filled values** puts back only the values crateCraft filled. A value you changed afterwards stays. Original Serato values stay.

**Undo last write** puts that snapshot back, including the record of what was filled.

The Rekordbox export loss report also says **filled from** the collection for a value that is still the one crateCraft carried.

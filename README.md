# FreqShow Audio Library

The public sound library of [FreqShow](https://github.com/shawndeprey/freqshow), a procedural audio engine and
editor for Godot 4. Every Sound here is a small `.freq` recipe (JSON) that the engine synthesises live: there is
no recorded audio in this repository.

The FreqShow app syncs this repository as its **FreqShow Audio Library**: the app compares `manifest.json` with
its installed copy and, on Sync, swaps in the whole snapshot of `master`.

## The tree

```
README.md          this page
categories.json    the registry: every kind, category and family allowed (UCS names where they fit)
catalogue.json     one row per Sound (name, description, tags, sliders, cost); generated, never edited
manifest.json      every file with its size and sha256, and the snapshot's version; generated on every push
sounds/<category>/<family>/<name>.freq        plain Sounds (one-shots and loops)
instruments/<category>/<family>/<name>.freq   Sounds that play notes
effects/<category>/<family>/<name>.freq       Sounds that process other audio
parts/<category>/<family>/<name>.freq         shared building blocks
```

Each family folder holds a `family.json` naming its design and its Universal Category System (UCS) category.
A family holds at most 20 Sounds and a category at most 30 families.

## Contributing

Sounds are submitted from inside the FreqShow app, not by pull request:

1. Build a **Synth** Sound in the app (only Synth Sounds can be submitted: no layers, links or recorded audio,
   at most 100 KB).
2. Right-click it in the Library and choose **Submit to the audio library**, pick its kind, category and family
   (or propose a new family), give it a file name and a note for the reviewer, and sign in with GitHub.
3. The app opens an issue here carrying the recipe. An Action checks it and comments with the result and a link
   to download the `.freq` file; a maintainer listens to it in the FreqShow app.
4. A maintainer reviews it and comments `/approve` (the Sound is committed to `master` and the issue closed) or
   `/reject <reason>`.

The full rules (naming, required facts, level and cost budgets) are in the FreqShow repository,
`docs/library.md`.

## Licence

No licence has been published for this library yet.

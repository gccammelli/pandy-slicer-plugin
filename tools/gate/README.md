# Merging and releasing

Nobody has to approve an engine update, so nothing here relies on anyone remembering the rules. GitHub refuses a merge
or a release until scripts have found proof that every check ran. Missing, damaged or outdated proof refuses.

## What a pull request must prove

The `merge-gate` status compares the pull request with main and works out what it needs:

| The change | Needs |
|---|---|
| Anything | `unit-tests` passes, the branch contains the newest main, every review thread is resolved |
| Anything but a version bump | two reviews by different models with nothing left to fix, and a finished CodeRabbit review, all of the exact commit |
| Anything that goes into the app | both engines sliced on a phone, in one build of exactly these app files |
| An engine, its version, its build scripts or the comparison in `equivalence/` | the full comparison with the official build. Shared code: both engines |
| Printers or settings disappear from `catalog.json` | the maintainer's label `maintainer-approved-…`; the gate names it, and it is only good for that list |
| Work from someone else's account or fork | the maintainer's approving review of the exact commit |

A path the gate doesn't know counts as part of the app. A CodeRabbit check that is green because the review was skipped
or rate-limited doesn't count: wait, then comment `@coderabbitai review`.

Bambu Studio's own output varies between runs, because its floating-shell detection reads memory it has already freed.
With that setting off it repeats itself, so there (`smoke-stable`) its engine must give the official G-code byte for byte
in five of five runs, without exceptions. The build for phones must do so too: its arithmetic can round differently, so a
match on a PC says nothing about it. It is emulated on the PC, and the app must contain exactly that file, without its
debug symbols. A case the official build doesn't repeat even with the setting off (`cases.varying()`) can't be held
to the same bytes, so the build for phones slices it with the default settings, as the build for PCs does below, and must
match one of the official outputs. With the default settings the engine slices the suite ten times, each compared with twenty official
outputs, and every case must match at least once. A case that never did gets one larger round (forty against eighty).
Before the first run the official build and both engines slice one plate each; if one of them can't, nothing is compared or recorded.
From then on every run is kept and counted, so repeating the command can't fish for a match. A case that never matches may only differ
if `known-differences.json` gives the reason:

    {"bambu 02.09.02.65": {"<case id>": "why this difference is harmless, and how that was measured"}}

Lost settings, refused slices and failed safety checks can't be excused that way.

## Producing the proof

In a clean checkout of the pull request's newest commit. `phone` and `parity` build the engines themselves, so an older
build can't stand in for it. Use a clone, not a git worktree, because the build containers see only that folder. The phone
needs both engines, so keep one checkout for this, with both sources under `third_party/`, and switch it from pull request to
pull request: only what changed is built again.

    python3 tools/gate/evidence.py catalog PR                    # app or engine changed: commit the result if it did
    python3 tools/gate/evidence.py parity PR --engine orca       # and bambu, as needed
    python3 tools/gate/evidence.py phone PR --serial SERIAL
    python3 tools/gate/evidence.py review PR [--answers FILE]    # answer wrong findings; the reviewer decides
    python3 tools/gate/evidence.py status PR                     # what is still missing

For someone else's pull request, read the change first, then run main's copy of these tools on it with
`PANDY_CHECKOUT=<folder>`: they refuse until the maintainer has approved that commit, because its code would run with this account.
If it changes `comparing.py` or `on_phone.py`, take that part in first, as a pull request of its own: records made by main's copy
don't count for a changed one.

`review --model` picks the reviewers. The `agy/` ones are Gemini and Claude on an Antigravity plan. agy's own sandbox lets a model
write files, run commands and go online, so `confined.py` runs it in a container (it needs Docker and the image named there): no
network but a proxy to four Google hosts, no privileges, a read-only disk, and an agent that can only read the review copy. It
never uses paid credits, and doesn't start when the weekly or five-hour quota that is left may not be enough to finish.
If any part of this fails, there is no review.

A change can't hide from its reviewers: the diff is made without the change's own `.gitattributes`, and the copy they read holds
every file exactly as it was committed. A change gets no review if it holds a binary file or a zero byte, or if there is a link or a submodule: the maintainer decides about such a file. This needs
git 2.41 or newer.

A reviewer that is asked again about the same commit gets its own findings back along with the answers. A pass that didn't judge
them doesn't count, so nobody can ask until the answer suits them.

Each posts a record as a comment. Do the reviews last: they are for one commit, while phone and comparison records stay
valid until the files they cover change.

What decides a comparison is in `comparing.py`, and a phone test in `on_phone.py` as well. Their records carry a hash of that
code without comments, docstrings and layout, and the gate refuses one that the commit's own version wouldn't have made. So a
change to what `comparing.py` does costs hours, in the next pull request that needs a comparison; `evidence.py`, which does the
rest, can change freely. Decide nothing about an engine there.

## Releasing

1. Merge a pull request that only raises `versionCode` and `versionName`. It needs no new tests.
2. On the machine with the signing key: `PANDY_KEYSTORE=… PANDY_KEYSTORE_PASSWORD=… python3 tools/gate/release.py draft --notes FILE`
3. `gh workflow run release.yml -f version=X.Y.Z`

If step 3 stops after the tag, run it again. If main has moved on by then, that version stays unpublished: raise the version once more.

The workflow publishes only if every commit since the last release passed the gate and `unit-tests`, main's protection is still on, the
APK has the release key, name and version, and its engines are byte for byte the ones tested on the phone.

## GitHub settings this depends on

- main: changes through pull requests only, squash only, threads resolved, `merge-gate` and `unit-tests` required from
  GitHub Actions, branch up to date, no bypass for anyone.
- Whoever may edit releases could publish by hand on a tag that a broken-off run left behind. GitHub can't refuse that, but the next
  release does, unless the APK is the one the workflow checked.
- `v*` tags: only the deploy key creates them, and not even the owner is an exception. Its private half is the secret
  `RELEASE_KEY` of the `release` environment, which only main's workflows may use, and there is no other copy. Nobody changes or
  deletes a version tag, the key included. The key has no exception on main.

`guard.py` is a Claude Code hook (PreToolUse, Bash) that stops commands changing these settings, adding a
`maintainer-approved-…` label, approving for the maintainer or going around the workflow. It only catches mistakes early and
would rather stop a harmless command than follow the shell in detail; what enforces the rules is GitHub.

## What this can't prove

- The records come from the maintainer's account. A script writes them, but whoever holds that account could forge one.
- Anyone who can push to this repository counts as the maintainer: GitHub doesn't record reliably who pushed a commit.
- A branch in this repository can carry a workflow of its own that posts a green status. The reviews are what would notice.
- The owner can still change the settings above, or add another deploy key, which the tag rule would accept as well. GitHub also
  lets administrators bypass an environment's rules unless that is switched off there. The hook stops Claude from doing any of
  this only where it is installed.
- Reviewers can read only a copy of the committed files, but they run as this user: OpenCode's own permissions hold them there.
- agy needs its sign-in data in the container's memory and `www.googleapis.com`, which serves other Google services too. Its
  tools can reach neither, an answer with a piece of that data is thrown away, and it reviews only the maintainer's own work.
- Withdrawing an approval, a label or a record takes the gate a minute to notice. To stop a merge at once, make it a draft.
- GitHub blocks `pull_request_target` in public repositories by default. So that no setting has to allow it, the gate hears of
  pushes, labels and reviews from `review-changed.yml`, which runs the pull request's own copy. Where that doesn't run (a first
  contribution waiting for permission, a conflict with main, `[skip ci]` in the newest commit's message) or was changed by the pull request, a new commit simply has no
  verdict and can't merge. But a verdict that is already there then outlives a label or approval that is withdrawn: make
  the pull request a draft, or run the Merge gate workflow by hand with its number.
- Of two pull requests with the same commit neither passes. If one of them moves on by a push, run the workflow by hand for the other.
- An app-only change repeats no comparison with the official build. Its engines are built from the same files as the compared
  ones and tested on the phone, but not shown to be the same bytes.
- A record's hash shows which version of the tools made it, not that the tools weren't bypassed. `gate.py` isn't part of it: what
  the two files use of it is listed in `test_tools.py`.
- Reviews prove that two models read the change and raised nothing they wanted fixed, not that it is right.
- The phone test builds the engines and shows which files ran, but a build reuses what its tools consider unchanged, and
  the release's own app code isn't compared with a rebuild.

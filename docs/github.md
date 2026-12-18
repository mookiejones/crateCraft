# GitHub

This repository is a local program. `server.py` binds `127.0.0.1` port `8765` and has no login. GitHub Actions builds and tests that program. It does not host the library server. GitHub Pages hosts the user guide from `docs/` and the isolated Storybook UI at `/storybook/`. Do not publish the port or put the process behind a tunnel.

The HTTP banner in `server.py` is `SeratoLibrary/1.0`. A release tag does not change that string.

## Workflows

| Workflow | When it runs | What it does |
|----------|----------------|--------------|
| CI | Push to `main`, and every pull request | Tests, typechecks and rebuilds the page and setup bundles, then audits the requirements files |
| CodeQL | Push to `main`, and every pull request | Analyzes the Python source. There is no autobuild |
| Dependency review | Pull requests only | Reviews dependency changes. It does not comment on the pull request |
| PR labels | Every pull request, including label changes | Fails when the pull request has none of the labels `.github/release.yml` uses for generated notes |
| Prepare release | Push to `main`, or a manual run on `main` | Drafts the next `vMAJOR.MINOR.PATCH` and notes since the latest final tag, uploads them as an artifact, and updates the open **Next release** issue. It does not create a tag or a GitHub Release |
| Milestone empty | A milestoned issue or same-repo pull request closes, or a manual run | When that GitHub milestone has no remaining open items, comments on the open **Next release** issue that it is ready to tag. It does not create a tag, close the milestone, or publish a GitHub Release |
| Release | Tag `v*.*.*`, or a manual run | Builds the macOS disk images, the Windows installer, and the portable zip. A tag also publishes a GitHub Release |
| Pages | Push to `main` when `docs/`, `.storybook/`, `src/`, `package.json`, the page CSS, or `.github/workflows/pages.yml` changes, a pull request that changes those paths, or a manual run | Builds the user guide with MkDocs and Storybook into one site tree. A push to `main` also publishes it. A pull request builds the site and does not publish it |

A push to `main` runs CI, CodeQL, and Prepare release once. When that push also changes `docs/`, the page, Storybook, or the Pages workflow, Pages runs too. A pull request runs CI, CodeQL, dependency review, and PR labels. A pull request that changes the guide or Storybook also builds the site. The two events do not both fire for the same commit on a feature branch, because CI, CodeQL, Pages, and Prepare release listen to `push` only on `main`. Prepare release does not run on pull requests. Milestone empty runs when a milestoned issue or same-repo pull request closes, not on every push.

Each workflow sets `permissions: contents: read` and a `timeout-minutes` value. The CI tests job allows 40 minutes, because a Windows run can take about 20 minutes and still grows with the suite. A job that needs more access sets its own permissions, which replace the workflow floor. CI, CodeQL, dependency review, PR labels, and Prepare release cancel an older run on the same group. The release workflow does not. Milestone empty does not cancel an in-progress run, because it may write a comment. The Pages workflow does not cancel an in-progress run, because a publish should finish. The Pages deploy job sets `contents: read`, `pages: write`, and `id-token: write`. The Prepare release job and the Milestone empty job set `contents: read` and `issues: write`. They cannot push a tag. The PR labels job needs only `contents: read`. It does not check out the repository.

Actions are pinned to a commit SHA. The trailing comment is the version Dependabot matches. Dependabot opens a weekly Monday pull request for Python dependencies, another for the Node toolchain (`typescript`, `esbuild`, and ESLint), and another for GitHub Actions. Each group is one pull request, with a `deps` commit prefix, and at most five Python pull requests stay open. The Node group is one pull request as well. TypeScript major versions stay out of that group while `typescript-eslint` 8.x asks for TypeScript below 6.1.

### CI

The test job is a matrix:

- `tests (ubuntu-latest, Python 3.12)`
- `tests (ubuntu-latest, Python 3.14)`
- `tests (windows-latest, Python 3.12)`
- `tests (macos-latest, Python 3.12)`

macOS runs the suite once, on Python 3.12. Python 3.14 stays on Ubuntu. A macOS minute costs ten Linux minutes, and the audio route's real paths and symlinks are the part that differs by operating system, so a second macOS interpreter is not in the matrix. Windows stays because the app ships a Windows build.

The Windows test job runs `python scripts/release_bundle.py check-tag` with `shell: bash` and `RELEASE_TAG` set to `v0.0.0`. No tag is passed on the command line. That is the same environment path the release job uses, and it runs on `windows-latest` for every pull request. `v0.0.0` is not a published release.

The frontend job runs on `ubuntu-latest`, `windows-latest`, and `macos-latest`. It installs Node 22. `package.json` sets `engines.node` to `>=22`. The job installs from `package-lock.json` with `npm ci`, runs `npx tsc --noEmit` and `npx tsc --noEmit -p e2e`, runs ESLint on `src` and `e2e` so `any` is rejected, runs the Vitest suite (`npm test`), runs `node scripts/build_frontend.mjs --check`, then installs Playwright's Chromium and runs `npx playwright test -c e2e/playwright.config.ts`. That check builds `static/app.js` and `static/wizard.js` in memory, does not write `static/`, and fails if either file or its sourcemap differs from the committed copy. The Playwright step screenshots the waveform with cues, a loop, the beatgrid, the shaded overview, a zoomed-in view, a zoomed-out view, and the unavailable note. Canvas shots are compared to the committed baselines. Every operating system uploads `e2e/output/` as `waveform-screenshots-<OS>`. Ubuntu installs the browser with `--with-deps`, then falls back to Chromium only if apt cannot reach the Ubuntu mirror. Windows and macOS install Chromium only. The check names are `frontend (ubuntu-latest)`, `frontend (windows-latest)`, and `frontend (macos-latest)`. On your machine:

```bash
npm ci
npx tsc --noEmit
npx tsc --noEmit -p e2e
npx eslint src e2e
npm test
node scripts/build_frontend.mjs --check
npx playwright install chromium
npx playwright test -c e2e/playwright.config.ts
```

The test job installs `requirements.txt`, then runs the suite. The Ubuntu Python 3.12 job also installs `pyright==1.1.407` and runs `python -m pyright waveform.py waveform_native.py tests/test_waveform.py` in strict mode (`pyrightconfig.json`). Those files are on the strict include list. The rest of the include list is not gated by this step. The suite imports `sentry-sdk` and `posthog`. On your machine the commands are:

```bash
python3 -m pip install -r requirements.txt
python3 -m pip install pyright==1.1.407
python3 -m pyright waveform.py waveform_native.py tests/test_waveform.py
python3 -m unittest discover -s tests -t . -v
```

Runners use `python -m pip install -r requirements.txt` and then `python` with the same unittest arguments. The suite builds a temporary database. It does not open the live Serato library. Settings and logs for the run stay in a temporary directory.

The `dependency audit` job installs `pip-audit==2.10.1` on Ubuntu with Python 3.12 and runs:

```bash
pip-audit --requirement requirements.txt --requirement requirements-build.txt --vulnerability-service osv
```

That audits the pinned files. It does not audit whatever else is installed on the runner.

### CodeQL

The job name is `analyze Python`. It runs on Ubuntu. The job permission is `contents: read` plus `security-events: write`. Code scanning uses this workflow. Do not also turn on the repository's default CodeQL setup, or the same code is scanned twice.

### Dependency review

The job name is `review dependency changes`. It needs only `contents: read`. A pull request from a fork can run this job, the test matrix, the frontend job, the dependency audit, CodeQL, and PR labels. Fork pull requests do not run the release workflow, so they do not mint attestations or publish a release.

### PR labels

The job name is `require a release-notes label`. It runs on every pull request, and again when labels change. The token is `contents: read` only. There is no checkout and no third-party action. One label from `.github/release.yml` is enough, whether that label is shown in the notes or hidden. `P1` and an empty label set fail. Dependabot pull requests pass because they already have `dependencies`. The check is not a required status on `main` until branch protection names it.

### Prepare release

A push to `main` (after the usual branch-protection merges) drafts the next version. `python scripts/prepare_release.py` reads the latest final `vMAJOR.MINOR.PATCH` tag, ignores `-rcN` / `-betaN` tags, and bumps the patch. It lists non-merge commit subjects since that tag. With no final tag, or with no commits since it, the script prints a skip reason, writes no file, and does not open or edit an issue. That skip is the no-backfill path: the first run does not invent historical tags.

When there is something to ship, the job writes `next-release.md`, uploads it as the `next-release` artifact, and updates the open GitHub issue titled **Next release**. If that issue is missing, the job creates one. If more than one is open, it edits the lowest number and does not open another. The issue body is the draft notes plus the reminder that publish is a tag push. The draft ends with one data-safety line. That line says nothing in the range changes crates or audio, or it names the library and audio writers that changed. A range that cannot be listed does not claim that nothing changed. A rolling pull request from `GITHUB_TOKEN` would not run CI, so the draft is that issue and the artifact. Merging this workflow, a dry-run, and `workflow_dispatch` never create a `v*.*.*` tag or a GitHub Release. The job token is `contents: read` plus `issues: write`.

GitHub does not run workflows from tags created by `GITHUB_TOKEN` in another workflow. Preparation never creates that tag. Charles (@mookiejones) publishes by pushing the tag locally, which is the step `release.yml` already listens to.

The job runs on `ubuntu-latest` only. It does not install the app requirements. A change to `scripts/prepare_release.py` does not start the macOS or Windows Release builds.

Run the same draft locally:

```bash
python3 scripts/prepare_release.py
python3 scripts/prepare_release.py --write /tmp/next-release.md
```

`--write` is skipped when there is nothing to prepare, and the path is left unwritten.

### Milestone empty

Closing the last open issue or pull request on a GitHub milestone does not tag a version. GitHub also leaves that milestone open. This job comments on the open **Next release** issue that the milestone is empty and ready to tag. Charles (@mookiejones) still chooses the tag (patch, minor, or major) and pushes it locally.

The job reads the live `open_issues` count from the milestones API, including pull requests. An unmilestoned close is a no-op. A fork pull request is skipped, because that event's token cannot comment. The workflow checks out the default branch, so it does not run the closed pull request's head. A matching `<!-- milestone-empty:N -->` comment already on the issue skips a second post. The job does not close the milestone, create a `v*.*.*` tag, or run `gh release`.

The token is `contents: read` plus `issues: write`. The job runs on `ubuntu-latest` only. It does not install the app requirements. A change to `scripts/milestone_empty.py` does not start the macOS or Windows Release builds. `workflow_dispatch` takes a milestone number and runs the same check.

Run the same decision locally:

```bash
python3 scripts/milestone_empty.py --milestone-number 8 --milestone-title "v1.4 Look and layout" --open-count 0 --write /tmp/comment.md
```

`--write` is skipped when the milestone still has open items, when the number is missing, or when the comments file already has that marker.

### Release

GitHub Releases is the only download. The workflow does not publish a Homebrew formula, a winget package, or a website.

`macos-latest` builds `crateCraft-macos-arm64.dmg`. That runner is Apple silicon. `macos-15-intel` builds `crateCraft-macos-x64.dmg`. PyInstaller does not produce a reliable universal binary from one Python install, so the two architectures are separate disk images. `macos-15-intel` is the GitHub-hosted Intel image and is scheduled to remain available through August 2027. `windows-latest` builds `crateCraft-windows-setup.exe` with Inno Setup 6.7.3 and `crateCraft-windows.zip`, the portable folder. The builds use Python 3.12, `requirements-build.txt` (`pywebview==6.2.1`, `pythonnet==3.2.1` and `clr-loader==0.3.1` on Windows, `sentry-sdk==3.0.1`, `posthog==8.3.0`, `miniaudio==1.71`, `cffi==2.1.1`, `pycparser==3.12`, `numpy==2.5.4`, and `pyinstaller==6.22.3`), and, on macOS, `requirements-macos.txt` (`pyobjc-core==13.1`, `pyobjc-framework-Cocoa==13.1`, `pyobjc-framework-Quartz==13.1`, `pyobjc-framework-WebKit==13.1`, `pyobjc-framework-Security==13.1`, and `pyobjc-framework-UniformTypeIdentifiers==13.1`). Source tests also cover Python 3.14. The frozen app embeds 3.12 only. The window uses the system web view. The spec excludes CEF and Qt WebEngine, so the installer does not bundle Chromium.

Sharing stays off until the person opts in. Setup asks with **No, don't share** and **Yes, share**. Esc cancels setup and does not save a choice. A missing key keeps that service off even after opt-in. If `static/wizard.js` did not load, the older dialog still saves a decline when it closes.

On a tag push, and only then, `python scripts/write_build_config.py` writes `_build_config.py` from the `SENTRY_DSN`, `POSTHOG_KEY`, and `POSTHOG_HOST` Actions secrets before PyInstaller runs. The step's condition is `github.event_name == 'push'` and a `refs/tags/v` ref. A `workflow_dispatch` run skips the step, so a manual build keeps the empty file that is committed and embeds no keys. The step prints whether each value was set. It does not print the value. A missing or empty secret writes an empty string, and that service stays off in the build. Forks do not receive these secrets. When a tag build does have keys, they are client keys inside the unsigned build. The copy of `_build_config.py` in git stays empty. A build from source uses that empty file. An environment variable of the same name overrides the baked file when someone runs from source. [PRIVACY.md](../PRIVACY.md) describes what a build with keys can send, and that sending stays off until the person opts in.

`python scripts/write_version.py` runs in every build job, including a pull request and a manual run, immediately before PyInstaller. It does not read secrets. When the ref is `refs/tags/v…`, `RELEASE_TAG` is the tag and `VERSION_COMMIT` is `github.sha`. The written module sets `VERSION` to that tag, `COMMIT` to the first 12 hex digits, and `SOURCE` to `release`. Any other ref leaves `RELEASE_TAG` empty. The script then uses `git describe --tags --always --dirty`, or writes `0.0.0+dev` with `SOURCE` `dev` when git fails. The copy of `_version.py` in git stays empty. `crateCraft.spec` reads that module. On Windows it writes `build/file_version_info.txt` and passes it as PyInstaller's `version`. The string file and product versions are the tag without the leading `v` (`1.2.3` or `1.2.3-rc1`). The numeric versions are `MAJOR.MINOR.PATCH.0`. Company name and product name are `crateCraft`. On macOS, `CFBundleShortVersionString` and `CFBundleVersion` are the numeric `MAJOR.MINOR.PATCH`. After PyInstaller, the Windows job runs `python scripts/release_bundle.py assert-version dist`. That reads `VS_VERSION_INFO` from `crateCraft.exe` and requires those fields to match the baked version. When `RELEASE_TAG` is set, the baked version must be that tag. Inno Setup receives the same tag without the leading `v`, or the leading `MAJOR.MINOR.PATCH` of that same version when the build is not a tag. `app_config.APP_VERSION`, `__version__`, and `GET /api/settings` `app_version` are the `version` field from `GET /api/version`. The frozen app reads `_version.py`.

The tag filter `v*.*.*` is a glob. `scripts/release_bundle.py check-tag` accepts `vMAJOR.MINOR.PATCH`, `vMAJOR.MINOR.PATCH-rcN`, and `vMAJOR.MINOR.PATCH-betaN`. `N` is one or more digits. `v1.2`, `1.2.3`, `v1.2.3-rc.1`, `v1.2.3-rc`, and `refs/tags/v1.2.3` are refused. The release job passes the tag in `RELEASE_TAG`, set by the Actions `env:` map from `github.ref_name`, and the step sets `shell: bash`. It does not expand `GITHUB_REF_NAME` in the shell. Run 40214779889 failed on Windows because PowerShell expanded that shell form to an empty string. The Windows CI job sets `RELEASE_TAG` and runs `check-tag` with no argument, under bash, so that path is not limited to a tag push.

A final tag is published with `gh release create --latest`. An `-rcN` or `-betaN` tag is published with `--prerelease --latest=false`. `scripts/release_bundle.py release-flags` prints those flags. The publish job runs only when the event is `push` and the ref is a tag. `workflow_dispatch` builds and uploads artifacts and does not publish, including when the selected ref is a tag. A `pull_request` cannot publish either: the publish condition requires `push`.

A pull request runs the three `build` legs when it changes `packaging/`, `crateCraft.spec`, `scripts/release_*`, `scripts/write_version.py`, `version_info.py`, `_version.py`, `.github/workflows/release.yml`, `desktop.py`, `waveform.py`, `waveform_native.py` (`waveform*.py`), `static/app.js`, `static/app.css`, `requirements.txt`, `requirements-build.txt`, or `requirements-macos.txt`. Each leg builds, smoke-tests, and uploads its artifact. The token for that job is `contents: read` only. `actions/upload-artifact` does not need `actions: write`. The job does not attest or publish. A step with no secrets runs `scripts/release_sign.py`, which prints `Signing skipped` and exits 0. The telemetry bake is not in that job, so the build keeps the empty `_build_config.py` from git. The version bake is in that job. It does not use a secret. A pull request stamps `git describe` or `0.0.0+dev`, and the Windows leg checks that resource. Sharing stays off until the person opts in, and a build from a pull request or from source has no keys to send.

Signing is a dormant hook in `scripts/release_sign.py`. The macOS step runs when `runner.os` is `macOS` and receives only `APPLE_CERTIFICATE_P12_BASE64`, `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_NOTARY_KEY_BASE64`, `APPLE_NOTARY_KEY_ID`, and `APPLE_NOTARY_ISSUER_ID`. The Windows app step runs when `runner.os` is `Windows` and receives only `WINDOWS_CERTIFICATE_PFX_BASE64` and `WINDOWS_CERTIFICATE_PASSWORD`. The installer step on Windows receives those same two Windows secrets. Those secrets are not configured. When every secret for that step is empty, the step prints `Signing skipped` and exits 0. When some are set and some are not, the step fails. The script does not print secret values. The Inno Setup script does not call SignTool.

On a tag push, each build job checks the tag, installs the build file, bakes `_build_config.py`, runs `npm ci` and `npm run build` so the frozen app contains the page bundle from the TypeScript sources, writes `_version.py` from the tag, runs `python -m PyInstaller crateCraft.spec`, checks the frozen architecture, checks the Windows version resource on that runner, runs the signing step for that OS, then packs. A pull request that builds the app does the same page build before PyInstaller. A manual run does the same work and skips the telemetry bake, so the frozen app has no telemetry keys. The version file is still written. A macOS job runs `pack-dmg`, which writes a UDZO disk image containing `crateCraft.app` and an Applications link, mounts that image, copies the app outside the repository, and launches it with `CRATECRAFT_SMOKE`. A Windows job runs `pack` for the portable zip, installs Inno Setup 6.7.3 after checking its SHA-256, compiles the installer, runs the signing hook on the installer, then installs it into a temporary directory and launches that copy. The smoke path binds `127.0.0.1` on a free port, writes the URL and a shutdown token to the marker, and does not open the library, a window, or telemetry. `CRATECRAFT_NO_WINDOW=1` and `--no-window` skip the window on a normal launch. The smoke path does not need that flag. The harness GET `/api/health` and POST `/api/shutdown` with the token. The launch environment keeps `PATH` and the operating-system variables the process needs. `HOME`, `USERPROFILE`, `LOCALAPPDATA`, and `APPDATA` are empty. `PYTHONPATH` is not passed through. A failure deletes the file the command was writing.

The pull-request `build` job only has `contents: read`. It builds, smoke-tests, and uploads the disk images, the portable zip, and the Windows installer. `release-build` runs on a tag push or a manual run and uploads the same files for the later jobs. `attest build provenance` downloads those artifacts and runs only on a tag push or a manual run. Its permissions are `contents: read`, `actions: read`, `id-token: write`, and `attestations: write`. A pull request never starts `release-build`, `attest`, or `publish`.

`publish GitHub release` runs only when the ref is `refs/tags/v…`. It downloads the four files, runs `check-binaries`, and runs `gh attestation verify` for each file against this repository. It does not launch any app. A Linux runner cannot mount the disk image or start the Windows executable. `check-binaries` checks the zip contents, including that every `.exe` in the portable zip is a 64-bit PE (`0x8664`), and the UDIF trailer. The installer must be a PE, and the check reads `packaging/crateCraft.iss` for `ArchitecturesInstallIn64BitMode=x64compatible` and `ArchitecturesAllowed=x64compatible`. Those two lines were already in the script. Inno Setup 6.7.3 writes that installer from `Setup.e32`, a 32-bit stub (`0x14c`), so the stub's machine field is not required to be `0x8664`. The publish job does not unpack the installer; the Windows build job installs that same tree and smokes it. The job then writes `SHA256SUMS`, checks it, attests it, and verifies that attestation. It refuses to continue if that release already exists. Otherwise it creates the release with `gh release create --generate-notes --verify-tag`, which groups pull requests from `.github/release.yml` (New features, Library safety, Fixes, Look and feel) and hides Dependabot plus `chore`, `tests`, `ci`, `documentation`, and the other exclude labels. A pull request with no matching label is omitted from those sections. The Full Changelog compare link still lists every merged pull request. It then appends `scripts/release-notes-footer.md`. The attached files are the two disk images, the installer, the portable zip, and `SHA256SUMS`. Its permissions are `contents: write`, `id-token: write`, and `attestations: write`.

A manual run of the Release workflow (`workflow_dispatch`) builds and attests the files and uploads them as artifacts. It does not publish a release. The publish job's condition requires `github.event_name == 'push'` as well as a `refs/tags/v` ref, so choosing a tag in the manual run still does not publish.

The size checks refuse a bundle under 8 MiB or over 250 MiB, and a zip, disk image, or installer under 4 MiB or over 180 MiB. The floor exists to catch a bundle that never collected the Python runtime. It is not a measurement of a healthy build. Page files are compared by content, which is the check that catches a missing stylesheet or script. After a real build, raise the floor so a healthy bundle is several times that number.

`pack` also refuses a zip that would overwrite an existing file, a symlink that leaves the bundle, an absolute link, a `..` entry, a zip-slip path, and an empty, newline, or NUL name. The macOS executable must be marked executable. The release names are `crateCraft-macos-arm64.dmg`, `crateCraft-macos-x64.dmg`, `crateCraft-windows-setup.exe`, `crateCraft-windows.zip`, and `SHA256SUMS`.

## What a download is

The builds are unsigned. macOS Gatekeeper and Windows SmartScreen warn before the app opens. The steps, including Removable Volumes on a Mac, are in [First install](first-install.md).

Confirm a download before you open it:

```bash
gh attestation verify crateCraft-macos-arm64.dmg --repo mookiejones/crateCraft
gh attestation verify crateCraft-macos-x64.dmg --repo mookiejones/crateCraft
gh attestation verify crateCraft-windows-setup.exe --repo mookiejones/crateCraft
gh attestation verify crateCraft-windows.zip --repo mookiejones/crateCraft
gh attestation verify SHA256SUMS --repo mookiejones/crateCraft
```

Quit Serato DJ Pro before you edit the library. The page is served on `127.0.0.1` only. The release does not contain a library.

## Cut a release

Preparation and publish are separate. Several merges can accumulate on `main` while the **Next release** issue stays current. Ordinary pushes to `main` never publish.

### Prepare

After a merge to `main`, Prepare release updates the **Next release** issue and the `next-release` artifact with the next patch tag and draft notes. You can also run `python3 scripts/prepare_release.py` locally. Edit the issue if the bump should be a minor or a major instead of a patch. Do not merge a bot tag. There is no bot tag. When a GitHub milestone has no remaining open items, Milestone empty adds a comment on that issue. That comment is a reminder. It is not a tag.

### Publish

Create the tag locally and push that tag. The Release workflow creates the GitHub Release. It does not create the tag. Only Charles (@mookiejones) does this step.

```bash
git tag -a v1.0.0 -m "Release v1.0.0."
git push origin v1.0.0
```

Use the next `vMAJOR.MINOR.PATCH` tag from the **Next release** issue. Push the tag only when `main` is the commit you want to ship. Published notes keep GitHub's generated notes, then the install footer, then the same data-safety line as the last line. `python3 scripts/prepare_release.py --safety-line` prints that line. When HEAD is the newest final tag, the line covers commits since the previous final tag.

To build without publishing, open Actions, choose Release, and run the workflow. Download the artifacts from that run. Those files are the same shape as a release, and they carry attestations, but they are not attached to a GitHub Release. `SHA256SUMS` is written by the publish job, so a manual run has the disk images, the installer, and the zip, and does not have the checksum file.

## User guide

The guide source is `docs/index.md`, `docs/quick-start.md`, `docs/first-install.md`, `docs/guide/`, `docs/coming-from-rekordbox.md`, `docs/panic.md`, `docs/is-my-library-safe.md`, and `docs/media/`. `docs/mkdocs.yml` is the site config. `docs/requirements-docs.txt` pins MkDocs. A local check is `mkdocs build --strict -f docs/mkdocs.yml`. The command writes `site/` next to `docs/`. The Pages job passes `-d` and does not publish that folder. Developer pages (`architecture.md`, `github.md`, `related-tracks.md`, `serato-library-tools.md`) and the wiki drafts (`wiki/*.md`) stay in `docs/` and are excluded from the site build. The pictures and GIFs for the Quick Start stay under `docs/wiki/images/` and the guide page uses them. README links that Quick Start first. The site nav links to the developer pages on GitHub under **For developers**.

The published URL is `https://mookiejones.github.io/crateCraft/`. Isolated React UI is `https://mookiejones.github.io/crateCraft/storybook/`. GitHub Pages accepts one artifact per deploy, so the Pages job copies the Storybook build into `storybook/` inside the MkDocs tree. `STORYBOOK_BASE` is `/crateCraft/storybook/` so Vite asset paths match that folder. Local `npm run storybook` still uses `/`.

One repository setting is required before the first publish. Open Settings, then Pages, then Build and deployment. Set Source to **GitHub Actions**. A push to `main` that changes the guide or Storybook then deploys the site. The workflow does not change that setting by itself.

The library server is still not on Pages. The site is the static guide plus Storybook.

## Repository settings

Secret scanning and push protection are on. Vulnerability alerts, Dependabot security updates, and private vulnerability reporting are on. Dependabot version updates are in `.github/dependabot.yml`. Private reports go to [the advisory form](https://github.com/mookiejones/crateCraft/security/advisories/new). Do not attach `master.sqlite`, `root.sqlite`, or audio.

The wiki stays enabled. Draft pages live in `docs/wiki/` and are excluded from the Pages build. Copy them into the wiki by hand. This repository does not push to the wiki. Discussions stay off. Issues use the templates in `.github/ISSUE_TEMPLATE/`. Blank issues are closed off. `.github/CODEOWNERS` names `@mookiejones` for the whole tree.

## Branch protection

Wait until CI, CodeQL, and a pull-request dependency review have each completed once. These checks must pass:

- `tests (ubuntu-latest, Python 3.12)`
- `tests (ubuntu-latest, Python 3.14)`
- `tests (windows-latest, Python 3.12)`
- `tests (macos-latest, Python 3.12)`
- `frontend (ubuntu-latest)`
- `frontend (windows-latest)`
- `frontend (macos-latest)`
- `analyze Python` (CodeQL)

The workflow also runs `tests (macos-latest, Python 3.12)` and `frontend (macos-latest)` on every pull request. Add those names to branch protection so they block a merge. Until an admin does that, they still run on every pull request, and the previous required set still gates `main`.

`dependency audit` and `review dependency changes` also run. They are not required checks. `review dependency changes` does not run on a direct push, so it cannot be a required status for every update of `main`.

A green check is not the whole merge. QA (Gatekeeper, account `mookiejones-qa`) reviews the pull request next and blocks any pull request lacking tests for its changes. If a new push dismisses the `mookiejones-qa` approval, re-request review. The team, including agents, may merge once `mookiejones-qa` approved the latest commit and all required checks are green. Only releases and tags (including pre-releases) need Charles's (@mookiejones) explicit OK. `main` is protected. Changes go in only through a pull request. Never push to `main`. Do not force-push to `main`. Admins can bypass these rules, but should not. `.github/CODEOWNERS` names `@mookiejones` for the whole tree. Documentation for the change is in the same pull request. Work that is not merged is labelled PREVIEW.

## Where a change has to land

A workflow, release, or GitHub setting change updates this file in the same commit. A change a DJ can see also updates the wiki drafts under `docs/wiki/` and the user guide under `docs/index.md` and `docs/guide/` in the same commit. Use the `updating-user-docs` skill. Behavior, the API, the layout, or the run path also updates [architecture.md](architecture.md). The run command or the layout summary also updates `CLAUDE.md` and `AGENTS.md`. They are copies of the same text. The README keeps the local test command and points here for Actions. After merge, copy `docs/wiki/` into the GitHub wiki by hand. This repository does not push the wiki. `SECURITY.md` keeps the attestation commands and the rule that the server stays on `127.0.0.1`. `PRIVACY.md` keeps what sharing can send. The release footer in `scripts/release-notes-footer.md` is what GitHub appends to the generated notes.

## Completion report

Every agent (Claude, Cursor, and others) finishes each issue with the completion report in `AGENTS.md` and `CLAUDE.md`. The report goes in the pull request body. When the work has an issue, the same report is the final comment on that issue. `CONTRIBUTING.md` and `.github/pull_request_template.md` use this template:

- **Issue:** link
- **PR and commit:** link and SHA
- **What changed:** up to 3 bullets
- **Proof:** the exact test commands with their pass counts, CI status, and a screenshot for UI changes
- **Not done / risks:**
- **Next:** what is needed from Charles (@mookiejones) or QA (`mookiejones-qa`)

Saying "done", without the issue link, the pull request link, the commit SHA, and the test output, does not count. Never claim work you did not push.

A "verified" or "done" claim without the captured output of the test command, the typecheck, and the lint command does not count. That pull request is unverified.

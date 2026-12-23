# Making a release

Pushing a tag that begins with `v` starts `.github/workflows/release.yml`. It
runs the tests and publishes

- the Debian package as a GitHub release,
- the container image as `ghcr.io/project-pharos/pharos:<version>` and `:latest`
  (`amd64` and `arm64`).

The Raspberry Pi image is started by hand afterwards (step 6).

Without a tag, every push to `master` that passes CI publishes the container
image as `:edge`, for trying things out before a release. `:latest` does not move.

## Version numbers

The same version is written in two ways:

| Kind | In the code | In the changelog and, with `v` in front, as the tag |
|------|-------------|------------------------------------------------------|
| Alpha | `0.0.2a1` | `0.0.2-alpha.1` |
| Beta | `0.0.1b1` | `0.0.1-beta.1` |
| Release | `0.0.1` | `0.0.1` |

An alpha becomes a pre-release on GitHub. Any other tag becomes the *latest*
release, which the download links in the readme point to, and is offered
as an update to every installation on the "stable" channel. `:latest` of the
container moves in both cases.

## Steps

1. **Merge** everything that belongs to the release into `master` and wait until
   CI is green: <https://github.com/project-pharos/Pharos/actions>. Try it once
   with a real stick.

2. **Get the current state.** `git status` must show no changes.

   ```bash
   git switch master
   git pull
   git status
   ```

3. **Set the version.** Enter the new numbers in the first two lines; the rest
   stays as it is.

   ```bash
   CODE=0.0.1b1
   NAME=0.0.1-beta.1

   sed -i "s/^__version__ = .*/__version__ = \"$CODE\"/" src/pharos/__init__.py
   sed -i "s/^version = .*/version = \"$CODE\"/" pyproject.toml
   sed -i "s/^## \[Unreleased\]$/## [Unreleased]\n\n## [$NAME]/" CHANGELOG.md
   ```

   Look at the result. Exactly three files have changed, and the notes in the
   changelog are now below the new version:

   ```bash
   git diff
   python3 -m pytest -q      # once before: sudo apt install python3-pytest python3-serial
   ```

4. **Commit, then push the tag.** Use the same terminal, because of `$NAME`. The
   last line starts the release.

   ```bash
   git commit -am "Release $NAME"
   git push
   git tag -a "v$NAME" -m "Pharos $NAME"
   git push origin "v$NAME"
   ```

5. **Check.** Wait until the workflow "Release" is green, then:

   ```bash
   docker run --rm --pull always "ghcr.io/project-pharos/pharos:$NAME" version
   ```

   This prints the version as it is in the code. The Debian package is on the
   [releases page](https://github.com/project-pharos/Pharos/releases).

6. **Raspberry Pi image.** On GitHub: *Actions* → *Pi image* → *Run workflow*,
   and enter the tag, for example `v0.0.1-beta.1`. The image is built from that
   tag and added to the release, which takes about half an hour, sometimes longer.

## Only for the first container image

If step 5 answers `denied` or `unauthorized`, the package is still private. On
GitHub open the organization → *Packages* → `pharos` → *Package settings* →
*Change visibility* → *Public*.

The image contains the source code, so this makes the code public as well.

## If something goes wrong

- **A job failed for an outside reason** (network, registry): open the run and
  choose *Re-run failed jobs*.
- **The release has a mistake**: fix it on `master` and release the next number.
  Do not move or reuse a published tag; others may already have that version.

## Updating an installation

| Installed as | How |
|--------------|-----|
| Container | `docker compose pull && docker compose up -d`, in the folder of `compose.yaml` |
| Debian package, Raspberry Pi image | *Settings* in the web interface; for an alpha install the new `.deb` |

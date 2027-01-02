<!--
Patch record of a release. Pushing a tag vX.Y.Z on a commit of main runs
.github/workflows/release-draft.yml, which runs the tests and creates the release as a
draft with generated notes and this template, with vX.Y.Z replaced by the tag.

To create the draft by hand instead:

  git archive --format=zip --prefix=claude-memory-sync-X.Y.Z/ -o claude-memory-sync-X.Y.Z.zip vX.Y.Z
  gh release create vX.Y.Z --verify-tag --draft --generate-notes \
    --title "Claude Memory Sync vX.Y.Z" \
    --notes-file .github/RELEASE_NOTES_TEMPLATE.md \
    claude-memory-sync-X.Y.Z.zip

Fill in the fields below, then publish the release. Add the deploy date once the
release is installed on the machines that use the plugin.
-->

## Patch record

- Release tag: vX.Y.Z
- Deployed (installed with `bash install.sh --upgrade`): YYYY-MM-DD
- Components updated: list them here. A grouped Dependabot pull request shows only its group name under "Dependency updates", so copy the packages from its description.
- CVEs and advisories addressed: none

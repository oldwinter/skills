# Copy and verify a stable selection

Choose a directory mirror when individual files need recovery. Choose an archive format when compression or metadata packaging is useful. Check the installed tool's options and the NAS's metadata capabilities first.

## Directory mirror

Use a unique empty staging destination on the verified NAS. Preserve selected relative paths without dereferencing symlinks. `rsync` can preserve normal metadata, but flags for ACLs, xattrs, numeric ownership, hardlinks and sparse files depend on required recovery properties and destination support.

An example for a quiescent ordinary directory is:

```bash
rsync -aH --partial -- "$source/" "$staging/"
rsync -aHnci --delete -- "$source/" "$staging/"
```

The second command is a checksum dry run. `-n` is required. Here `--delete` only reports destination extras, not deletion from the source. Require exit status zero and no unexplained itemized differences. Do not use `-L`, `--remove-source-files`, `--ignore-existing` or `--ignore-errors` to create a success result.

These commands do not by themselves preserve ACLs, xattrs, all ownership semantics or an active database snapshot. Add required, supported metadata handling explicitly. If the NAS cannot represent required metadata, choose an archive format or report the limitation.

Verify the source's full selected inventory before and after verification. If writers cannot be ruled out or content changes, retain source and mark incomplete. A second matching rsync pass cannot prove future inactivity.

Test representative restored files and links in a separate scratch directory. Keep complete comparison evidence, not just a few sample checksums.

## Compressed archive

Create the archive without source-removal flags. Use a format that preserves the required metadata and sparse files. Store its full member listing and a source content/metadata manifest.

Check the compressor exit status and archive readability. Restore or compare every selected member against the stable source. Checksum the finished archive for future integrity checks. Do not use a listing, a successful compression exit or the archive checksum alone as proof that all source data was captured.

## Receipt and failure behavior

Record copy and verification commands, exit status, source and destination filesystem identities, selection, time criterion, content comparison, metadata limitations and restore evidence.

If the NAS disconnects, becomes read-only or fills up, keep the source. Do not retry into the underlying local mount directory. Revalidate the mount before any resume. Keep partial artifacts clearly marked and exclude them from source disposal decisions.

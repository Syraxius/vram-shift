# Desktop dependency notices

Cargo archives sometimes omit the workspace license. The index binds the
affected crate and version to a checked copy of the upstream notice and
a link to the source archive. Rust plist uses the spelling LICENCE.
For selectors, the source files reference the Mozilla Public License 2.0.
The corresponding unmodified source archives are linked in the index.
For libappindicator-sys we use the offered MIT option.

Regenerate both target inventories with packaging/notices.py after dependency
updates. Review newly missing text against the crate's published source
revision and include its digest here. Keep the downloaded terms unmodified.

# Arrow: rehitch

- **Style**: [Keel](https://github.com/AliKHaliliT/My-Styles/tree/main/Keel), the installable Python package template in [arrows/rehitch](../../arrows/rehitch/README.md).
- **Serves**: question 1, question 2, question 3, and question 4 of [the questions](../QUESTIONS.md), providing the cross-platform Python converter library, CLI, and synthetic fixture suite that test every empirical hypothesis locally.
- **Reproduce**: Inside `arrows/rehitch`, run `.venv/bin/pytest -q` (44 tests covering 16 single-hop routes, 64 two-hop chains, 3-OS codecs, and offline boundary/archival suites).
- **Claims resting on it**:
  - [0005. Turn-graph reconstruction verified across four harnesses](../claims/0005-turn-graph-reconstruction-verified-across-four-harnesses.md)
  - [0006. XML provenance round-trips verified across multi-hop chains](../claims/0006-xml-provenance-round-trips-verified-across-multi-hop-chains.md)
  - [0007. Project-slug and URI codecs verified across three operating systems](../claims/0007-project-slug-and-uri-codecs-verified-across-three-oses.md)
  - [0008. Boundary trimming and offline overflow archival verified](../claims/0008-boundary-trim-and-overflow-archival-verified-offline.md)
- **Verified**: 0005 at 6a5460bd89a9f52cb58312d6bd45ca2ebe1a28f9, 0006 at 6a5460bd89a9f52cb58312d6bd45ca2ebe1a28f9, 0007 at 6a5460bd89a9f52cb58312d6bd45ca2ebe1a28f9, 0008 at 6a5460bd89a9f52cb58312d6bd45ca2ebe1a28f9.

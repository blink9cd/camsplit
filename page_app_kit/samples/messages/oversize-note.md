# Oversize message: generated in tests, not committed

The contract caps an encoded page-to-Swift message at 4 MiB (4,194,304 bytes). A fixture over
that size would bloat the repository for no gain, so the oversize case is built at test time:
take `fill.json` and pad its `request` with a string long enough that the encoded message is
one byte over the cap, and also test one exactly at the cap, which must pass. The expected
error kind for the oversize message is `bad-message`.

# Security policy

## Reporting a vulnerability

Please report it privately through GitHub:
[Report a vulnerability](https://github.com/DigitalArchon/SealedLore/security/advisories/new)
(the repository's **Security** tab). Include the details and, if you can, steps to reproduce.
Don't open a public issue or pull request for a vulnerability.

You'll get a reply as soon as I can manage. This is a one-person project with no bug bounty,
but reports are taken seriously and credited in the fix unless you'd rather not be named.

## Supported versions

Only the latest release (or `master`) gets fixes.

## What's in scope

Anything that breaks one of SealedLore's promises, which the
[user manual](docs/manual.md) sets out, for example:

- a request going over plain http to anywhere but this computer, its local network or a Tor
  onion service, or a certificate going unchecked;
- a request that carries a key, a prompt or a picture following a redirect off https, or from
  the internet into this computer or its network;
- an API key going to any address but the one it was saved for without your say-so, reaching
  `config.json` when the keychain was chosen, or going over plain http to another machine
  without being asked about first;
- anything from a private scene reaching any model but the scene's own, or a scene or chat
  kept in memory only reaching the disk;
- a chat or private scene going on less private than it was made (on another endpoint, or a
  less private model) without your say-so;
- an end-to-end encrypted model's text (NanoGPT's `private/` models, Tinfoil) leaving this
  computer unsealed, a reply being opened that the attested enclave did not seal, or Tinfoil's
  connection not being pinned to its attested key;
- flaws in TEE attestation (a model's own evidence, Chutes' instances, or RedPill's gateway's
  report a model may be attested through) or in the reply checks, or a mark, badge or message
  claiming more than was attested;
- a picture reaching an image model, a file or a backup with its hidden data (location,
  camera, comments), or a picture or prompt sent that you didn't approve;
- a model's reply making the window load anything, run script or open a link;
- a scenario, plot file, story backup, character card or lorebook from someone else writing
  outside its own folder, or doing more than being read;
- phone access: a story you didn't share reaching a phone, a phone paired without the
  four-digit check, or the server answering anything but its onion address;
- a release's AppImage that doesn't rebuild byte for byte from its tag, or whose attestation
  doesn't verify.

Weaknesses in upstream projects (NanoGPT, Tinfoil, Chutes, RedPill, Qt, Tor and so on) should
go to those projects, though a heads-up is welcome if SealedLore can mitigate them.

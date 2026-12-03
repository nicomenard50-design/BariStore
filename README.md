<p align="center"><img src="baristore/logo.png" width="112" alt="BariStore"></p>

<h1 align="center">BariStore</h1>

<p align="center"><b>An app store for iPhone and iPad that needs no computer.</b><br>
Install, refresh and update sideloaded apps with a free Apple ID.</p>

<p align="center"><a href="#install">Install</a> ·
<a href="docs/shortcut.md">Shortcuts</a> ·
<a href="docs/how-it-works.md">How it works</a></p>

> [!NOTE]
> BariStore runs in [a-Shell](https://apps.apple.com/app/id1473805438) or
> [a-Shell mini](https://apps.apple.com/app/id1543537943). Coming from Open Minis or rootshell?
> [About users on Minis & rootshell](docs/switching.md).

## Install

On an iPhone or iPad with iOS 27 or newer:

1. Get [a-Shell](https://apps.apple.com/app/id1473805438) or
   [a-Shell mini](https://apps.apple.com/app/id1543537943), and
   [LocalDevVPN](https://apps.apple.com/app/id6755608044), from the App Store.
2. Paste this line into a-Shell:

   ```sh
   curl -fsSL https://raw.githubusercontent.com/nicomenard50-design/BariStore/main/docs/install.sh | sh
   ```

3. Type `baristore`. The store opens and guides you through the rest.

## Use

| Command | |
|---|---|
| `baristore` | Opens the store. |
| `baristore refresh` | Refreshes all apps, without opening the store. |
| `baristore openjit APP` | Opens an app with JIT (`APP`: its identifier, as My Apps shows it). |
| `baristore update` | Updates BariStore. |
| `baristore log` | Prints the log, to share when something goes wrong. |

Keep a-Shell open while BariStore works: iOS stops it in the background.
[Shortcuts](docs/shortcut.md) make it one tap: BariStore on the Home Screen, Refresh all (every day by itself, if
you like) and Open an app with JIT.

## What it does

- **No computer, no second device:** pairing, signing and installing happen on the iPhone or iPad itself.
- **All 3 app slots stay yours:** BariStore runs inside a-Shell or a-Shell mini.
- **Refresh in seconds:** only the profiles are renewed, nothing is signed or uploaded again.
- **JIT with one tap** for emulators and other JIT apps, inside LiveContainer too.
- **Sources and updates:** app sources, any IPA from Files, one-tap updates, beta tracks per app.
- **Your App IDs, your icons:** reuse or type App IDs, keep or drop extensions, Increased Memory Limit, any
  picture as an app's icon.
- **LiveContainer:** send an app or an IPA straight into it; LiveContainer2 and LiveContainer3 run more apps at
  once.
- **iPhone and iPad with one Apple ID:** export the certificate on one, import it on the other.
- **Enterprise certificates:** sign with a .p12 and its profile instead of an Apple ID.
- **Works with the other tools:** SideStore, AltStore, LiveContainer and StikDebug get the pairing file or the
  certificate.

More: [BariStore Shortcuts](docs/shortcut.md) · [How it works](docs/how-it-works.md) ·
[Pairing in a-Shell](docs/pairing.md) · [About users on Minis & rootshell](docs/switching.md)

MIT licence ([LICENSE](LICENSE)). Not affiliated with Apple.

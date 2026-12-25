# Sterling.ipa

The iPhone app, ready to sideload. GitHub builds it from `ios/` on the `iphone-app` branch and tries it on simulated iPhones
with iOS 18, 26 and 27. This branch only holds the finished file.

- It isn't signed. Your sideloading app does that with your own Apple account. With a free one, Apple stops the app opening
  after 7 days, until it's signed again.
- There's no address in it. The first time it opens, it asks where Sterling is.

## For Claude, when someone asks for the app

Everything comes from github.com, so this works where other sites are blocked:

    git clone --depth 1 --branch iphone-app-file THIS_REPO /tmp/sterling-app

Then give them `/tmp/sterling-app/Sterling.ipa` to download, just as it is. It isn't meant to be opened, unpacked or renamed.
`Sterling.ipa.sha256` is there to check it arrived whole.

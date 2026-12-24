# Sterling as an iPhone app

The phone page in an app of its own: its own icon, no Safari bars, a proper message when Sterling can't be reached, and it
gets going again by itself if iOS stops the page. The page still comes from the box, so an upgrade to Sterling is in the app
at once. The app only has to be built again when something in this folder changes.

## Building it

Push to the `iphone-app` branch. One of GitHub's Macs builds it, taps through it in a simulated iPhone against a pretend
Sterling, and keeps two things: `Sterling` (the app, `Sterling.ipa`) and `tried` (pictures and logs).

    gh run download --name Sterling --dir /tmp/app
    python3 ios/my-copy.py /tmp/app/Sterling.ipa http://ADDRESS:8000 ~/Downloads/Sterling.ipa

The second line is optional. It puts the address in, so it needn't be typed on the phone. Don't commit that copy.

## Putting it on a phone

It isn't signed, and iPhones only open signed apps. With a free Apple account that's done by a sideloading tool, over a USB
cable. On Linux: [iloader](https://github.com/nab138/iloader) (its GitHub page and iloader.app are the only official places).

1. Plug the phone in, unlock it, and tap Trust.
2. In iloader: sign in, choose Import IPA, and pick `Sterling.ipa`.
3. On the phone, once: Settings, General, VPN & Device Management, tap the account and Trust it. Then Settings, Privacy &
   Security, Developer Mode, on. It restarts.
4. Open Sterling and type the PIN.

**Apple's rules for a free account:** an app stops opening after 7 days, until step 2 is done again. What it remembers is kept.
At most 3 apps like this on a phone. A paid developer account makes it a year.

**It counts as a new browser.** The PIN is typed again, and whether phone chats show on the wall starts at its usual setting.

**A new address:** Settings, Sterling, Address.

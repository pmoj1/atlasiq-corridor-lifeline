# AtlasIQ macOS cloud client

This is a small native AppKit application with an embedded WKWebView. It connects to an existing HTTPS AtlasIQ deployment. It does not bundle Python, start local agents, turn GitHub Pages into a backend, or keep the Mac awake. The cloud server owns monitoring, calculations, model budgets, evidence and Chief of Staff execution.

## Connect a deployment

1. Start AtlasIQ and enter the deployed backend origin, for example `https://your-atlasiq-server.onrender.com`.
2. The app checks `/api/health` over normal certificate-verified HTTPS. A compatible AtlasIQ JSON response must pass before the server is saved.
3. Sign in through the server's existing workspace access form. The app does not bundle an access token or model API key.
4. Choose **Agent Office** after signing in. The shared workspace, map and other tools remain available through the server UI.

An origin has no path, query, fragment or embedded credentials. Non-HTTPS addresses, alternate ports, numeric IP addresses, local names and GitHub/GitHub Pages addresses are rejected. Public HTTPS DNS hosts are supported; this check is not a DNS-rebinding or server-ownership verifier. Use only a deployment you control and recognise. Changing the address stops the old embedded page and checks the replacement server.

Only the server address is stored in native preferences. WebKit uses its normal persistent website data store for the server's authentication cookies; cookie validity and expiry remain controlled by AtlasIQ. The app does not inject credentials, alter the API's authentication rules or bypass certificate failures.

The Workspace menu provides Reload, Agent Office, Change Cloud Server, Open in Browser and GitHub Downloads. User-clicked external HTTPS evidence links open in the default browser. Redirects cannot silently move the embedded workspace to a different origin. File/custom protocols, automatic popup windows, embedded downloads and camera/microphone capture are not enabled. Use **Workspace → Open in Browser** for the existing assessment and briefing export controls. The browser performs those downloads normally.

## Build and verification

The release build targets **macOS 13 or later**. Apple Silicon and Intel artifacts are produced by the repository's desktop build pipeline; this source has no third-party native dependency. A direct Apple Silicon compiler check is:

```sh
xcrun swiftc desktop/macos/AtlasIQ.swift \
  -o /tmp/AtlasIQ-client-test \
  -target arm64-apple-macos13.0 \
  -framework AppKit -framework WebKit
/tmp/AtlasIQ-client-test --self-test
/tmp/AtlasIQ-client-test --version
plutil -lint desktop/macos/Info.plist
```

The self-test runs before creating an application or making a network request. It checks 33 accepted/rejected-origin, canonicalisation and same-origin navigation assertions. App version comes from the built bundle, with a standalone compiler fallback of `0.3.0`.

Initial verification on the current Apple Silicon Mac: compilation, all 33 assertions, `--version` and property-list validation passed. This is separate from DMG mounting, installed-app UI testing, signing/notarisation and a live cloud connection. The first-run screen accurately reports an unconfigured server; no cloud URL or successful connection is fabricated.

The health checker uses an ephemeral session, same-origin HTTPS redirects only, timeouts and a 64 KiB response cap enforced while data arrives. It requires a successful JSON health response with the AtlasIQ service name. Page-load status does not claim that agents are running; current agent state remains the backend's responsibility.

A self-built or ad-hoc-signed bundle is not an Apple-notarised distribution. Public release signing requires the appropriate Developer ID certificate and notarisation credentials. No operating-system security setting is changed by this client.

"""Build AtlasIQ's native cloud client and a reproducible-layout DMG on macOS."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
VERSION = '0.3.0'

def run(*args):
    subprocess.run([str(a) for a in args], check=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', default=str(ROOT/'dist'/'macos'))
    parser.add_argument('--arch', choices=('arm64','x86_64'), default='arm64')
    parser.add_argument('--identity', default='-', help='Developer ID identity; default ad-hoc development signature')
    args=parser.parse_args()
    if sys.platform!='darwin': parser.error('A macOS runner is required')
    out=Path(args.out).expanduser().resolve();out.mkdir(parents=True,exist_ok=True)
    stage=out/('stage-'+args.arch)
    if stage.exists():
        if stage.is_symlink() or not stage.is_dir(): parser.error('Unsafe staging path')
        shutil.rmtree(stage)
    app=stage/'AtlasIQ.app'; mac=app/'Contents'/'MacOS';resources=app/'Contents'/'Resources'
    mac.mkdir(parents=True);resources.mkdir()
    run('xcrun','swiftc','-O','-target',args.arch+'-apple-macos13.0','-framework','Cocoa','-framework','WebKit',ROOT/'desktop/macos/AtlasIQ.swift','-o',mac/'AtlasIQ')
    info=plistlib.loads((ROOT/'desktop/macos/Info.plist').read_bytes())
    info.update(CFBundleShortVersionString=VERSION,CFBundleVersion='3',CFBundleIconFile='AtlasIQ.icns',LSMinimumSystemVersion='13.0')
    (app/'Contents'/'Info.plist').write_bytes(plistlib.dumps(info))
    run('xcrun','swiftc','-O','-framework','Cocoa',ROOT/'desktop/macos/Icon.swift','-o',out/'make-icon')
    iconset=out/'AtlasIQ.iconset';iconset.mkdir(exist_ok=True)
    run(out/'make-icon',iconset)
    run('iconutil','-c','icns',iconset,'-o',resources/'AtlasIQ.icns')
    (resources/'Build.json').write_text(json.dumps({'version':VERSION,'architecture':args.arch,'repository':'https://github.com/pmoj1/atlasiq-corridor-lifeline','backend':'User-configured HTTPS cloud server','signature':'ad-hoc; not notarized' if args.identity=='-' else 'Developer ID; notarization separate'},indent=2)+'\n')
    run('codesign','--force','--options','runtime','--sign',args.identity,app)
    run('codesign','--verify','--strict','--verbose=2',app)
    run(mac/'AtlasIQ','--self-test') if args.arch==os.uname().machine else None
    (stage/'Applications').symlink_to('/Applications',target_is_directory=True)
    signature_note = 'This development preview is ad-hoc signed and not Apple-notarized. No Developer ID certificate is configured.' if args.identity == '-' else 'This build has a configured signing identity. Apple notarization has not been performed or verified.'
    (stage/'READ ME.txt').write_text('AtlasIQ '+VERSION+' cloud client\n\nDrag AtlasIQ.app into Applications. Open it and configure the HTTPS address of your AtlasIQ cloud service. The cloud server owns data and monitoring; quitting this app does not stop the server. GitHub hosts source and downloads, not the live Python backend.\n\n'+signature_note+' Do not disable Gatekeeper or other system protections. A normally trusted distribution requires Developer ID signing and Apple notarization.\n\nNo access token, OpenAI key, database or local project dependency is bundled.\n')
    dmg=out/('AtlasIQ-'+VERSION+'-macOS-'+args.arch+'.dmg')
    if dmg.exists(): dmg.unlink()
    run('hdiutil','create','-volname','AtlasIQ','-srcfolder',stage,'-format','UDZO','-ov',dmg)
    run('hdiutil','verify',dmg)
    digest=hashlib.sha256(dmg.read_bytes()).hexdigest()
    (out/(dmg.name+'.sha256')).write_text(digest+'  '+dmg.name+'\n')
    print(json.dumps({'dmg':str(dmg),'sha256':digest,'bytes':dmg.stat().st_size,'notarized':False},indent=2))

if __name__=='__main__': main()

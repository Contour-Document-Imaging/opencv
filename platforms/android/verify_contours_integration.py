#!/usr/bin/env python3
"""Verify native packaging, ABI/ELF alignment, and local OpenCV publication metadata."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import xml.etree.ElementTree as ET
import zipfile

ABIS = ('arm64-v8a', 'armeabi-v7a', 'x86', 'x86_64')


def elf_alignment(data):
    assert data[:4] == b'\x7fELF' and data[5] == 1
    if data[4] == 2:
        offset = struct.unpack_from('<Q', data, 32)[0]
        size, count = struct.unpack_from('<HH', data, 54)
        fields = (8, 16, 48, '<Q')
    else:
        offset = struct.unpack_from('<I', data, 28)[0]
        size, count = struct.unpack_from('<HH', data, 42)
        fields = (4, 8, 28, '<I')
    loads = []
    for i in range(count):
        pos = offset + size * i
        if struct.unpack_from('<I', data, pos)[0] == 1:
            off, addr, alignment = [struct.unpack_from(fields[3], data, pos + delta)[0] for delta in fields[:3]]
            assert (off - addr) % alignment == 0
            loads.append(alignment)
    assert loads
    return loads


def artifact(path):
    return {'path': str(path), 'bytes': path.stat().st_size,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def main(args):
    output = args.opencv_output
    profile = json.loads((output / 'verification.json').read_text())
    aar = Path(profile['aar'])
    report = {'opencv': artifact(aar), 'sdk': {}, 'apks': {},
              'minimum_sdk': 24, 'compile_sdk': 35, 'target_sdk': 35}
    sdk_aar = args.sdk / 'contours-ai/build/outputs/aar/contours-ai-release.aar'
    module_aar = args.sdk / 'opencv/build/outputs/aar/opencv-release.aar'
    with zipfile.ZipFile(sdk_aar) as z:
        native = [name for name in z.namelist() if name.endswith('.so')]
        assert set(native) == {f'jni/{abi}/libcontours-lib.so' for abi in ABIS}, native
        report['sdk'] = artifact(sdk_aar)
        report['sdk']['native_entries'] = native
    with zipfile.ZipFile(aar) as custom, zipfile.ZipFile(module_aar) as module:
        for abi in ABIS:
            for name in ('libopencv_java5.so', 'libc++_shared.so'):
                assert custom.read(f'jni/{abi}/{name}') == module.read(f'jni/{abi}/{name}'), (abi, name)
        report['opencv_module'] = artifact(module_aar)
        for abi in ABIS:
            apk = args.sdk / f'app/build/outputs/apk/debug/app-{abi}-debug.apk'
            with zipfile.ZipFile(apk) as z:
                native = [name for name in z.namelist() if name.endswith('.so')]
                assert not any('libopencv_java4' in name for name in native)
                expected = {f'lib/{abi}/{name}' for name in ('libopencv_java5.so', 'libc++_shared.so', 'libcontours-lib.so')}
                assert set(native) == expected, (abi, native)
                item = artifact(apk)
                item['native'] = {}
                for name in native:
                    data = z.read(name)
                    alignments = elf_alignment(data)
                    threshold = 4096 if name.endswith('libc++_shared.so') and abi in ('armeabi-v7a', 'x86') else 16384
                    assert min(alignments) >= threshold, (name, alignments)
                    if not name.endswith('libcontours-lib.so'):
                        assert data == custom.read(name.replace('lib/', 'jni/', 1)), name
                    item['native'][name] = {'bytes': len(data), 'alignment': alignments}
                badging = subprocess.check_output([str(args.android_sdk / 'build-tools/35.0.0/aapt2'), 'dump', 'badging', str(apk)], text=True)
                assert re.search(r"(?:sdkVersion|minSdkVersion):'24'", badging)
                assert "targetSdkVersion:'35'" in badging
                subprocess.run([str(args.android_sdk / 'build-tools/35.0.0/zipalign'), '-c', '-P', '16', '4', str(apk)], check=True)
                item['zip_alignment_passed'] = True
                report['apks'][abi] = item
    pom = args.sdk / 'contours-ai/build/publications/release/pom-default.xml'
    root = ET.parse(pom).getroot()
    ns = {'m': 'http://maven.apache.org/POM/4.0.0'}
    deps = [{tag: dep.findtext('m:' + tag, namespaces=ns) for tag in ('groupId', 'artifactId', 'version', 'scope')}
            for dep in root.findall('.//m:dependency', ns)]
    opencv = [dep for dep in deps if dep['artifactId'] == 'opencv']
    assert len(opencv) == 1 and opencv[0]['version'] == '5.2.0-contours', opencv
    report['opencv_dependency'] = opencv[0]
    runtime = json.loads((output / 'runtime-verification.json').read_text())
    assert runtime['aar_sha256'] == report['opencv']['sha256']
    assert runtime['page_size'] == 16384
    assert 'Load integrated contours-lib.so from sample APK' in runtime['checks']
    report['runtime'] = runtime
    destination = output / 'contours-integration-verification.json'
    destination.write_text(json.dumps(report, indent=2) + '\n')
    print('Verified SDK AAR, OpenCV module, four APKs, native hashes/ELF alignment, ZIP alignment, publication dependency, and runtime report.')
    print('Report:', destination)
    print('SDK AAR MiB:', round(report['sdk']['bytes'] / 1048576, 2))
    print('OpenCV AAR MiB:', round(report['opencv_module']['bytes'] / 1048576, 2))
    for abi, apk in report['apks'].items():
        print(abi, 'APK MiB:', round(apk['bytes'] / 1048576, 2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('sdk', 'opencv-output', 'android-sdk'):
        parser.add_argument('--' + name, type=Path, required=True)
    main(parser.parse_args())

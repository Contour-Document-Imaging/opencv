#!/usr/bin/env python3
"""Derive a narrow OpenCV export/binding profile from the Contours SDK sources."""
import argparse
import json
from pathlib import Path
import re
import subprocess


def main(args):
    args.output.mkdir(parents=True, exist_ok=True)
    generated = args.output / 'include/opencv2'
    generated.mkdir(parents=True, exist_ok=True)
    (generated / 'opencv_modules.hpp').write_text(''.join(
        '#define HAVE_OPENCV_' + m.upper() + '\n' for m in ('core', 'imgproc', 'geometry', 'flann', 'dnn')))
    # Java helpers shipped with OpenCV are part of the supported surface too.
    trees = [args.sdk / 'contours-ai/src/main', args.source / 'modules/java/generator/android',
             args.source / 'modules/java/generator/android-21']
    methods = {'core': {'Core': set()}, 'imgproc': {'Imgproc': set()},
               'geometry': {'Geometry': {'getRotationMatrix2D'}}}
    classes = {'Core': 'core', 'Imgproc': 'imgproc'}
    for root in trees:
        for p in root.rglob('*'):
            if p.suffix in ('.java', '.kt'):
                text = p.read_text()
                for cls, module in classes.items():
                    methods[module][cls].update(re.findall(r'\b' + cls + r'\.([A-Za-z_]\w*)\s*\(', text))
    methods['imgproc']['Imgproc'].discard('getRotationMatrix2D')
    serializable = {m: {c: sorted(names) for c, names in classes.items()} for m, classes in methods.items()}
    (args.output / 'java-functions.json').write_text(json.dumps(serializable, indent=2) + '\n')
    # Obtain the exact C++ imports without changing the SDK source tree.
    native = args.sdk / 'contours-ai/src/main/cpp/contours-lib.cpp'
    include = args.source / 'build-custom-android/OpenCV-android-sdk/sdk/native/jni/include'
    if args.headers:
        include = args.headers
    # Prefer source public headers, including the restored Darknet declarations.
    includes = [args.source / f'modules/{m}/include' for m in ('core', 'imgproc', 'geometry', 'flann', 'dnn')]
    includes.extend((args.output / 'include', include))
    toolchain = next((args.ndk / 'toolchains/llvm/prebuilt').iterdir())
    symbols = set()
    # ARM32's mangling of size_t differs from ARM64's; include all target variants.
    for abi, target in [('arm64-v8a', 'aarch64-linux-android24'), ('armeabi-v7a', 'armv7a-linux-androideabi24'),
                        ('x86', 'i686-linux-android24'), ('x86_64', 'x86_64-linux-android24')]:
        obj = args.output / (abi + '.o')
        cmd = [str(toolchain / 'bin/clang++'), '--target=' + target, '-std=c++17', '-Os', '-DNDEBUG', '-fPIC', '-c',
               *['-I' + str(p) for p in includes], str(native), '-o', str(obj)]
        subprocess.run(cmd, check=True)
        nm = subprocess.check_output([str(toolchain / 'bin/llvm-nm'), '--undefined-only', str(obj)], text=True)
        symbols.update(line.split()[-1] for line in nm.splitlines() if line.split() and ('2cv' in line.split()[-1]))
    # Preserve public cv::Exception RTTI across the native library boundary.
    symbols.update(('_ZTIN2cv9ExceptionE', '_ZTSN2cv9ExceptionE', '_ZNK2cv9Exception4whatEv'))
    content = '{\n  global:\n    JNI_OnLoad*;\n    Java_*;\n'
    content += ''.join('    ' + name + ';\n' for name in sorted(symbols))
    content += '  local: *;\n};\n'
    (args.output / 'opencv.exports').write_text(content)
    (args.output / 'profile.json').write_text(json.dumps({'sdk': str(args.sdk), 'java': serializable,
                                                       'cpp_exports': sorted(symbols),
                                                       'darknet_source': 'OpenCV 4.12.0'}, indent=2) + '\n')
    print('Java methods:', json.dumps(serializable))
    print('C++ exports:', len(symbols))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('sdk', 'source', 'ndk', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--headers', type=Path)
    main(parser.parse_args())

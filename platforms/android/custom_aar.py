#!/usr/bin/env python3
"""Package and validate the Android build produced by custom_opencv_stripped.sh."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

ABIS = ('arm64-v8a', 'armeabi-v7a', 'x86', 'x86_64')
MODULES = {'core', 'flann', 'geometry', 'imgproc', 'dnn', 'java', 'java_bindings_generator'}


def cache_values(path):
    return dict(re.findall(r'^([^/#\n][^:\n]*):[^=\n]+=(.*)$', path.read_text(), re.M))


def package(args):
    source, build, output = args.source, args.build, args.output
    sdk = build / 'OpenCV-android-sdk'
    project = output / 'project'
    project.mkdir(parents=True, exist_ok=True)
    template = source / 'platforms/android/aar-template'
    # Reuse the repository's Gradle/plugin versions and wrapper.
    for name in ('gradle', 'gradlew', 'gradlew.bat', 'build.gradle', 'settings.gradle', 'gradle.properties'):
        src, dst = template / name, project / name
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
    (project / 'local.properties').write_text(f'sdk.dir={args.sdk}\n')
    main = project / 'OpenCV/src/main'
    main.mkdir(parents=True, exist_ok=True)
    # Clear only generated staging files, never repository sources.
    for name in ('java', 'jniLibs', 'res', 'resources'):
        dst = main / name
        if dst.exists():
            shutil.rmtree(dst)
    shutil.copytree(sdk / 'sdk/java/src', main / 'java',
                    ignore=shutil.ignore_patterns('NativeCameraView.java', '*.kt', 'osgi'))
    utils = main / 'java/org/opencv/android/Utils.java'
    text = utils.read_text()
    if '    public static Mat loadResource(' in text:
        start = text.index('    public static Mat loadResource(')
        end = text.index('    /**', start)
        text = text[:start] + text[end:]
    for line in ('import org.opencv.imgcodecs.Imgcodecs;\n',
                 'import java.io.ByteArrayOutputStream;\n', 'import org.opencv.core.CvType;\n'):
        text = text.replace(line, '')
    utils.write_text(text)
    for java in (main / 'java').rglob('*.java'):
        text = java.read_text()
        java.write_text(re.sub(r'(?m)^[ \t]+$', '', text))
    # Keep the generated SDK usable with the same Java subset as the final AAR.
    shutil.rmtree(sdk / 'sdk/java/src')
    shutil.copytree(main / 'java', sdk / 'sdk/java/src')
    shutil.copytree(sdk / 'sdk/java/res', main / 'res')
    licenses = main / 'resources/META-INF/opencv-licenses'
    shutil.copytree(sdk / 'sdk/etc/licenses', licenses)
    shutil.copy2(source / 'LICENSE', licenses / 'OpenCV-LICENSE')
    shutil.copy2(source / 'modules/dnn/src/darknet/LICENSE', licenses / 'Darknet-NOTICE')
    shutil.copy2(args.ndk / 'NOTICE.toolchain', licenses / 'Android-NDK-toolchain-NOTICE')
    toolchain = next((args.ndk / 'toolchains/llvm/prebuilt').iterdir())
    triples = dict(zip(ABIS, ('aarch64-linux-android', 'arm-linux-androideabi', 'i686-linux-android', 'x86_64-linux-android')))
    for abi in ABIS:
        dst = main / 'jniLibs' / abi
        dst.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sdk / f'sdk/native/libs/{abi}/libopencv_java5.so', dst)
        shutil.copy2(toolchain / 'sysroot/usr/lib' / triples[abi] / 'libc++_shared.so', dst)
        subprocess.run([str(toolchain / 'bin/llvm-strip'), '--strip-unneeded', str(dst / 'libc++_shared.so')], check=True)
        shutil.copy2(dst / 'libc++_shared.so', sdk / f'sdk/native/libs/{abi}/libc++_shared.so')
    (main / 'AndroidManifest.xml').write_text('<manifest xmlns:android="http://schemas.android.com/apk/res/android"/>\n')
    (project / 'OpenCV/consumer-rules.pro').write_text(
        '# JNI also looks up exception classes, constructors, and fields by name.\n'
        '-keep class org.opencv.** { *; }\n')
    (project / 'OpenCV/build.gradle').write_text('''plugins { id 'com.android.library' }
android {
    namespace 'org.opencv'
    compileSdk 35
    ndkVersion '28.0.13004108'
    defaultConfig {
        minSdk 24
        targetSdk 35
        consumerProguardFiles 'consumer-rules.pro'
    }
    buildFeatures { buildConfig true }
    compileOptions {
        sourceCompatibility JavaVersion.VERSION_17
        targetCompatibility JavaVersion.VERSION_17
    }
    buildTypes { release { minifyEnabled false } }
}
''')
    with (output / 'package.log').open('w') as log:
        result = subprocess.run(['./gradlew', ':OpenCV:assembleRelease', '--console=plain'],
                                cwd=project, stdout=log, stderr=subprocess.STDOUT)
    print((output / 'package.log').read_text())
    result.check_returncode()
    version_h = (source / 'modules/core/include/opencv2/core/version.hpp').read_text()
    version = '.'.join(re.search(rf'^#define\s+CV_VERSION_{part}\s+(\d+)', version_h, re.M)[1]
                       for part in ('MAJOR', 'MINOR', 'REVISION'))
    final = output / 'outputs' / f'opencv-custom-{version}.aar'
    final.parent.mkdir(exist_ok=True)
    shutil.copy2(project / 'OpenCV/build/outputs/aar/OpenCV-release.aar', final)
    args.aar = final
    verify(args)


def verify(args):
    toolchain = next((args.ndk / 'toolchains/llvm/prebuilt').iterdir())
    readelf = toolchain / 'bin/llvm-readelf'
    report = {'aar': str(args.aar), 'aar_bytes': args.aar.stat().st_size,
              'sha256': hashlib.sha256(args.aar.read_bytes()).hexdigest(),
              'ndk': (args.ndk / 'source.properties').read_text().strip(),
              'sdk': {'minimum': 24, 'compile': 35, 'target': 35},
              'features': {'dnn': True, 'darknet_importer': True, 'java_dnn': False,
                           'onnx_importer': False, 'onnx_runtime': False,
                           'protobuf': False, 'tflite_importer': False, 'shared_cpp_runtime': True}, 'abis': {},
              'usage_profile': json.loads((args.build / 'profile/profile.json').read_text())}
    with zipfile.ZipFile(args.aar) as aar:
        assert aar.testzip() is None
        native = [n for n in aar.namelist() if n.endswith('.so')]
        assert set(native) == {f'jni/{abi}/{lib}' for abi in ABIS for lib in ('libopencv_java5.so', 'libc++_shared.so')}, native
        manifest = aar.read('AndroidManifest.xml').decode()
        assert re.search(r'minSdkVersion="24"', manifest), manifest
        # AGP omits target/compile SDK attributes from library manifests.
        gradle = (args.output / 'project/OpenCV/build.gradle').read_text()
        assert re.search(r'compileSdk\s+35\b', gradle)
        assert re.search(r'targetSdk\s+35\b', gradle)
        metadata = aar.read('META-INF/com/android/build/gradle/aar-metadata.properties').decode()
        assert re.search(r'^minCompileSdk=35$', metadata, re.M), metadata
        with zipfile.ZipFile(io.BytesIO(aar.read('classes.jar'))) as jar:
            classes = jar.namelist()
            assert 'META-INF/opencv-licenses/OpenCV-LICENSE' in classes
            packages = {n.split('/')[2] for n in classes if n.startswith('org/opencv/') and n.count('/') >= 3}
            assert packages <= {'core', 'flann', 'geometry', 'imgproc', 'dnn', 'android', 'utils'}, packages
            for name in ('core/Core', 'core/Mat', 'imgproc/Imgproc', 'geometry/Geometry', 'android/Utils', 'android/OpenCVLoader'):
                assert f'org/opencv/{name}.class' in classes, name
            assert not any(n.startswith('org/opencv/dnn/') for n in classes)
            assert not any('NativeCameraView' in n for n in classes)
            report['java_packages'] = sorted(packages)
            report['java_class_count'] = sum(n.endswith('.class') for n in classes)
        for abi in ABIS:
            cache = cache_values(args.build / abi / 'CMakeCache.txt')
            modules = {m.removeprefix('opencv_') for m in cache['OPENCV_MODULES_BUILD'].split(';')}
            assert modules == MODULES, (abi, modules)
            for flag in ('OPENCV_DNN_DARKNET_ONLY',):
                assert cache.get(flag) == 'ON', (abi, flag, cache.get(flag))
            for flag in ('WITH_PROTOBUF', 'BUILD_PROTOBUF', 'WITH_ONNXRUNTIME', 'WITH_FLATBUFFERS', 'OPENCV_DNN_TFLITE', 'OPENCV_DNN_MLAS'):
                assert cache.get(flag) == 'OFF', (abi, flag, cache.get(flag))
            config = (args.build / abi / 'cvconfig.h').read_text()
            assert not re.search(r'^#define\s+HAVE_PROTOBUF\b', config, re.M)
            ninja = (args.build / abi / 'build.ninja').read_text()
            assert 'opencv-onnx.pb.cc' not in ninja
            assert 'liblibprotobuf.a' not in ninja
            assert cache['ANDROID_STL'] == 'c++_shared'
            assert cache['ANDROID_ABI'] == abi
            assert cache['ANDROID_PLATFORM'] == 'android-24'
            assert cache['BUILD_LIST'] == 'core,imgproc,dnn,java'
            assert cache['CMAKE_BUILD_TYPE'] == 'Release'
            assert cache['BUILD_TESTS'] == cache['BUILD_PERF_TESTS'] == 'OFF'
            assert cache['ENABLE_THIN_LTO'] == 'ON'
            data = aar.read(f'jni/{abi}/libopencv_java5.so')
            machine = int.from_bytes(data[18:20], 'little')
            assert machine == {'arm64-v8a': 183, 'armeabi-v7a': 40, 'x86': 3, 'x86_64': 62}[abi]
            lib = args.output / f'verify-{abi}.so'
            lib.write_bytes(data)
            headers = subprocess.check_output([str(readelf), '-lW', str(lib)], text=True)
            loads = [line.split() for line in headers.splitlines() if line.strip().startswith('LOAD ')]
            assert loads
            alignments = [int(row[-1], 16) for row in loads]
            assert all(a >= 16384 for a in alignments), (abi, headers)
            assert all((int(row[1], 16) - int(row[2], 16)) % 16384 == 0 for row in loads)
            sections = subprocess.check_output([str(readelf), '-SW', str(lib)], text=True)
            assert '.debug_info' not in sections and '.symtab' not in sections
            dynamic = subprocess.check_output([str(readelf), '-dW', str(lib)], text=True)
            needed = re.findall(r'\(NEEDED\).*?\[(.*?)\]', dynamic)
            assert set(needed) <= {'libm.so', 'libdl.so', 'liblog.so', 'libjnigraphics.so', 'libz.so', 'libc.so', 'libandroid.so', 'libc++_shared.so'}, needed
            symbols = subprocess.check_output([str(readelf), '--dyn-syms', '--wide', str(lib)], text=True)
            for removed in ('ONNXImporter', 'opencv_onnx', '_ZN6google8protobuf'):
                assert removed not in symbols, (abi, removed)
            assert 'readNetFromDarknet' in symbols
            assert 'readNetFromONNX' not in symbols
            assert 'readNetFromTFLite' not in symbols
            assert 'Java_org_opencv_dnn_' not in symbols
            for symbol in ('Java_org_opencv_android_Utils_nBitmapToMat2', 'Java_org_opencv_geometry_Geometry_getRotationMatrix2D'):
                assert symbol in symbols, (abi, symbol)
            report['abis'][abi] = {'native_bytes': len(data), 'modules': sorted(modules),
                                    'compressed_bytes': aar.getinfo(f'jni/{abi}/libopencv_java5.so').compress_size,
                                    'sha256': hashlib.sha256(data).hexdigest(),
                                    'load_segment_alignment': alignments, 'needed': needed,
                                    'stripped': True, 'dnn_jni_exports': True}
            lib.unlink()
            runtime = args.output / f'verify-runtime-{abi}.so'
            runtime.write_bytes(aar.read(f'jni/{abi}/libc++_shared.so'))
            rt_headers = subprocess.check_output([str(readelf), '-lW', str(runtime)], text=True)
            rt_align = [int(line.split()[-1], 16) for line in rt_headers.splitlines() if line.strip().startswith('LOAD ')]
            assert all(a >= (16384 if abi in ('arm64-v8a', 'x86_64') else 4096) for a in rt_align)
            report['abis'][abi]['cpp_runtime'] = {'bytes': runtime.stat().st_size, 'load_segment_alignment': rt_align}
            runtime.unlink()
    report_path = args.output / 'verification.json'
    report_path.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('package', 'verify'))
    for name in ('source', 'build', 'output', 'sdk', 'ndk'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--aar', type=Path)
    args = parser.parse_args()
    (package if args.action == 'package' else verify)(args)

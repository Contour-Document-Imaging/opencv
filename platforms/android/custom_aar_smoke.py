#!/usr/bin/env python3
"""Test the usage-stripped OpenCV AAR and compare restored Darknet with OpenCV 4.12."""
import argparse
from array import array
import hashlib
import json
import math
import os
from pathlib import Path
import re
import random
import struct
import subprocess
import sys
import zipfile

TRIPLES = {'arm64-v8a': 'aarch64-linux-android', 'armeabi-v7a': 'armv7a-linux-androideabi',
           'x86': 'i686-linux-android', 'x86_64': 'x86_64-linux-android'}


def darknet_weights(cfg, path):
    sections = []
    for raw in cfg.read_text().splitlines():
        line = raw.split('#', 1)[0].strip()
        if line.startswith('['):
            sections.append((line.strip('[]'), {}))
        elif '=' in line and sections:
            key, value = line.split('=', 1)
            sections[-1][1][key.strip()] = value.strip()
    channels = int(sections[0][1].get('channels', 3))
    out_channels = []
    rng = random.Random(1729)
    with path.open('wb') as f:
        f.write(struct.pack('<iiiQ', 0, 2, 0, 0))
        for kind, p in sections[1:]:
            if kind == 'convolutional':
                filters, size = int(p['filters']), int(p['size'])
                groups = int(p.get('groups', 1))
                f.write(bytes(filters * 4))  # biases or batchnorm beta
                if int(p.get('batch_normalize', 0)):
                    f.write(struct.pack('<f', 1.) * filters)  # gamma
                    f.write(bytes(filters * 4))               # mean
                    f.write(struct.pack('<f', 1.) * filters)  # variance
                n = filters * (channels // groups) * size * size
                if cfg.name == 'tiny.cfg':
                    f.write(struct.pack('<f', 1.) * n)
                else:
                    scale = math.sqrt(6.0 / ((channels // groups) * size * size))
                    values = array('f', (rng.uniform(-scale, scale) for _ in range(n)))
                    if sys.byteorder != 'little':
                        values.byteswap()
                    f.write(values.tobytes())
                channels = filters
            elif kind == 'route':
                ids = [int(v) for v in p['layers'].split(',')]
                channels = sum(out_channels[i if i >= 0 else len(out_channels) + i] for i in ids)
                channels //= int(p.get('groups', 1))
            elif kind not in ('maxpool', 'upsample', 'yolo'):
                raise ValueError('Unsupported synthetic-weight fixture section: ' + kind)
            out_channels.append(channels)
    return int(sections[0][1].get('channels', 3))


def main(args):
    source = Path(__file__).resolve().parents[2]
    work = args.output / 'smoke'
    work.mkdir(parents=True, exist_ok=True)
    adb = [str(args.sdk / 'platform-tools/adb'), '-s', args.serial]
    abi = subprocess.check_output(adb + ['shell', 'getprop', 'ro.product.cpu.abi'], text=True).strip()
    pages = int(subprocess.check_output(adb + ['shell', 'getconf', 'PAGE_SIZE'], text=True).strip())
    with zipfile.ZipFile(args.aar) as aar:
        for name, entry in [('classes.jar', 'classes.jar'), ('libopencv_java5.so', f'jni/{abi}/libopencv_java5.so'),
                            ('libc++_shared.so', f'jni/{abi}/libc++_shared.so')]:
            (work / name).write_bytes(aar.read(entry))
    if args.apk:
        with zipfile.ZipFile(args.apk) as apk:
            assert apk.read(f'lib/{abi}/libopencv_java5.so') == (work / 'libopencv_java5.so').read_bytes()
            (work / 'libcontours-lib.so').write_bytes(apk.read(f'lib/{abi}/libcontours-lib.so'))
    (work / 'tiny.cfg').write_text('[net]\nwidth=2\nheight=2\nchannels=1\n[convolutional]\nbatch_normalize=1\nfilters=1\nsize=1\nstride=1\npad=0\nactivation=leaky\n')
    models = [work / 'tiny.cfg', args.contours_sdk / 'contours-ai/src/main/assets/yolo/yolov4-tiny.cfg',
              args.contours_sdk / 'contours-ai/src/main/assets/id/idv2.cfg']
    fixtures = []
    for cfg in models:
        local = work / cfg.name
        if cfg != local:
            local.write_bytes(cfg.read_bytes())
        weights = local.with_suffix('.weights')
        channels = darknet_weights(local, weights)
        fixtures.append((local, weights, channels, 2 if cfg.name == 'tiny.cfg' else 320))
    (work / 'OpenCVSmoke.java').write_text('''
import java.io.*;
import org.opencv.core.*;
import org.opencv.imgproc.Imgproc;
import org.opencv.geometry.Geometry;
import org.opencv.android.Utils;
import android.graphics.Bitmap;
public class OpenCVSmoke {
    static native float[] forwardNative(long input, String cfg, String weights, int channels, int side, boolean tiny);
    static void check(boolean ok, String why) { if (!ok) throw new AssertionError(why); }
    public static void main(String[] args) throws Exception {
        String root = args[0];
        boolean reference = args[1].equals("reference");
        System.load(root + "/libc++_shared.so");
        System.load(root + (reference ? "/libopencv_java4.so" : "/libopencv_java5.so"));
        System.load(root + "/libopencv_smoke.so");
        if (!reference && new File(root + "/libcontours-lib.so").exists()) {
            System.load(root + "/libcontours-lib.so");
        }
        String name = args[2];
        int channels = Integer.parseInt(args[3]), side = Integer.parseInt(args[4]);
        Mat input = null;
        if (!reference) {
            Mat image = new Mat(2, 2, CvType.CV_8UC1, new Scalar(7));
            Mat resized = new Mat();
            Imgproc.resize(image, resized, new Size(4,4));
            MatOfDouble mean = new MatOfDouble(), stddev = new MatOfDouble();
            Core.meanStdDev(resized, mean, stddev);
            check(Math.abs(mean.toArray()[0] - 7) < 1e-8, "mean/resize");
            Mat rotation = Geometry.getRotationMatrix2D(new Point(0,0), 90, 1);
            check(rotation.rows() == 2 && rotation.cols() == 3, "rotation matrix");
            Bitmap bitmap = Bitmap.createBitmap(2,2,Bitmap.Config.ARGB_8888);
            Mat rgba = new Mat(); Utils.bitmapToMat(bitmap,rgba); Utils.matToBitmap(rgba,bitmap);
            check(rgba.channels() == 4, "bitmap roundtrip");
            input = new Mat(new int[]{1,channels,side,side}, CvType.CV_32F, new Scalar(0));
            if (name.equals("tiny")) input.put(new int[]{0,0,0,0}, new float[]{-2,1,3,-4});
            else {
                float[] pixels = new float[channels*side*side];
                for (int i=0;i<pixels.length;i++) pixels[i] = ((i*17)%251)/250.0f;
                input.put(new int[]{0,0,0,0}, pixels);
            }
            image.release(); resized.release(); mean.release(); stddev.release(); rotation.release(); rgba.release(); bitmap.recycle();
        }
        float[] result = forwardNative(input == null ? 0 : input.nativeObj,
                root+"/"+name+".cfg", root+"/"+name+".weights", channels, side, name.equals("tiny"));
        check(result.length > 0, "empty inference output");
        if (name.equals("tiny")) {
            float[] expected = {-0.2f,1,3,-0.4f};
            check(result.length == 4, "tiny output shape");
            for (int i=0;i<4;i++) check(Math.abs(result[i]-expected[i]) < 1e-5, "tiny inference value");
        }
        try (DataOutputStream stream = new DataOutputStream(new FileOutputStream(root+"/"+name+".bin"))) {
            for (float value: result) { check(Float.isFinite(value), "nonfinite inference output"); stream.writeFloat(value); }
        }
        if (input != null) input.release();
        System.out.println("OPENCV_SMOKE_OK " + args[1] + " " + name + " " + result.length);
    }
}
''')
    java = Path(os.environ['JAVA_HOME']) / 'bin'
    subprocess.run([str(java/'javac'), '-cp', str(work/'classes.jar') + os.pathsep + str(args.sdk/'platforms/android-35/android.jar'),
                    '-d', str(work), str(work/'OpenCVSmoke.java')], check=True)
    subprocess.run([str(args.sdk/'build-tools/35.0.0/d8'), '--min-api', '24', '--lib', str(args.sdk/'platforms/android-35/android.jar'),
                    '--output', str(work/'smoke.jar'), str(work/'OpenCVSmoke.class'), str(work/'classes.jar')], check=True)
    toolchain = next((args.ndk/'toolchains/llvm/prebuilt').iterdir())
    reference_ndk = args.reference_ndk or args.ndk
    ref_toolchain = next((reference_ndk/'toolchains/llvm/prebuilt').iterdir())
    results = {}
    for mode in ('custom', 'reference') if args.reference else ('custom',):
        headers = (args.reference/'native/jni/include') if mode=='reference' else (source/'build-custom-android/OpenCV-android-sdk/sdk/native/jni/include')
        libs = (args.reference/'native/libs'/abi) if mode=='reference' else work
        compile_cmd = [str(toolchain/'bin/clang++'), '--target='+TRIPLES[abi]+'24', '-std=c++17', '-fPIC', '-shared', '-Os',
                       '-I'+str(headers), str(source/'platforms/android/custom_aar_darknet_smoke.cpp'),
                       '-L'+str(libs), '-lopencv_java4' if mode=='reference' else '-lopencv_java5', '-lc++_shared',
                       '-Wl,-z,max-page-size=16384', '-o', str(work/'libopencv_smoke.so')]
        if mode=='reference': compile_cmd.append('-DOPENCV_REFERENCE4=1')
        subprocess.run(compile_cmd, check=True)
        remote = '/data/local/tmp/opencv-contours-'+mode
        subprocess.run(adb+['shell','mkdir','-p',remote],check=True)
        if mode=='reference':
            runtime_triple = 'arm-linux-androideabi' if abi=='armeabi-v7a' else TRIPLES[abi]
            runtime=ref_toolchain/'sysroot/usr/lib'/runtime_triple/'libc++_shared.so'
            files=[args.reference/'native/libs'/abi/'libopencv_java4.so',runtime]
        else: files=[work/'libopencv_java5.so',work/'libc++_shared.so']
        files += [work/'libopencv_smoke.so',work/'smoke.jar']
        if mode == 'custom' and args.apk:
            files.append(work / 'libcontours-lib.so')
        for cfg,weights,_,_ in fixtures: files.extend((cfg,weights))
        for p in files: subprocess.run(adb+['push',str(p),remote+'/'],check=True,stdout=subprocess.DEVNULL)
        mode_results={}
        for cfg,weights,channels,side in fixtures:
            name=cfg.stem
            result=subprocess.run(adb+['shell',f'CLASSPATH={remote}/smoke.jar app_process /system/bin OpenCVSmoke {remote} {mode} {name} {channels} {side}'],
                                  text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            print(result.stdout);result.check_returncode();assert 'OPENCV_SMOKE_OK' in result.stdout
            local=work/(mode+'-'+name+'.bin')
            subprocess.run(adb+['pull',remote+'/'+name+'.bin',str(local)],check=True,stdout=subprocess.DEVNULL)
            data=local.read_bytes(); values=struct.unpack('>'+str(len(data)//4)+'f',data)
            assert all(math.isfinite(v) for v in values)
            mode_results[name]={'values':len(values),'sha256':hashlib.sha256(data).hexdigest()}
        results[mode]=mode_results
    if args.reference:
        for cfg,_,_,_ in fixtures:
            name=cfg.stem
            a=(work/('custom-'+name+'.bin')).read_bytes();b=(work/('reference-'+name+'.bin')).read_bytes()
            assert len(a)==len(b),(name,len(a),len(b))
            av=struct.unpack('>'+str(len(a)//4)+'f',a); bv=struct.unpack('>'+str(len(b)//4)+'f',b)
            error=max(abs(x-y) for x,y in zip(av,bv))
            scaled=max(abs(x-y)/(1e-5+1e-4*abs(y)) for x,y in zip(av,bv))
            assert scaled <= 1,(name,error,scaled)
            results['custom'][name]['max_error_vs_4_12']=error
            results['custom'][name]['max_scaled_error_vs_4_12']=scaled
    report={'serial':args.serial,'abi':abi,'page_size':pages,'aar':str(args.aar.resolve()),
            'aar_sha256':hashlib.sha256(args.aar.read_bytes()).hexdigest(),
            'native_sha256':hashlib.sha256((work/'libopencv_java5.so').read_bytes()).hexdigest(),
            'checks':['JNI Mat interoperability','core mean/stddev','imgproc resize','geometry rotation','Bitmap/Mat roundtrip',
                      'Darknet config and weights loading','Darknet CPU forward'],
            'fixtures':'Deterministic nonzero synthetic weights/inputs; actual SDK configurations and a tiny numeric fixture',
            'comparison_tolerance':{'absolute':1e-5,'relative':1e-4},'results':results}
    if args.apk:
        report['integrated_apk'] = str(args.apk.resolve())
        report['checks'].append('Load integrated contours-lib.so from sample APK')
    (args.output/'runtime-verification.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('aar','sdk','ndk','output','contours-sdk'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--serial',required=True)
    parser.add_argument('--reference',type=Path)
    parser.add_argument('--reference-ndk',type=Path)
    parser.add_argument('--apk',type=Path)
    main(parser.parse_args())

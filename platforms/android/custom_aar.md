Custom OpenCV for the Contours Android SDK
=========================================

Run `bash custom_opencv_stripped.sh` from the OpenCV checkout. The script works
from any current directory, validates NDK 28.0.13004108, derives a profile from the
sibling `contours-ai-android-sdk` project, compiles four ABIs, installs the SDK,
packages an AAR, and verifies its contents. `build_custom_opencv.sh` is a
compatibility entry point for the same script.

Prerequisites are JDK 17, Python 3, Android SDK platform/build tools 35, Android
SDK CMake 3.22.1 with Ninja, and NDK 28.0.13004108. Set `ANDROID_HOME` and
`ANDROID_NDK_HOME` if needed. `CONTOURS_SDK`, `JAVA_HOME`, `CMAKE`, `NINJA`,
`JOBS`, `BUILD_DIR`, and `AAR_DIR` can override the defaults. Output directories
must be dedicated to this build: the generated SDK/staging files are replaced,
while per-ABI compilation caches are retained. No OpenCV repository source files
are deleted.

```sh
export ANDROID_HOME="$HOME/Library/Android/sdk"
export ANDROID_NDK_HOME="$ANDROID_HOME/ndk/28.0.13004108"
bash ./custom_opencv_stripped.sh
```

Outputs:

* `build-custom-android/OpenCV-android-sdk`: headers, curated Java sources,
  native libraries, resources, and native CMake metadata.
* `build-custom-aar/outputs/opencv-custom-5.2.0.aar`: the Java/JNI AAR.
* `build-custom-android/profile`: Java method lists, C++ exports derived from
  `contours-lib.cpp` for all ABIs, and profile metadata.
* `build-custom-aar/verification.json`: archive hashes, sizes, module set,
  feature settings, runtime dependencies, stripping, and ELF alignment.

`BUILD_LIST=core,imgproc,dnn,java` excludes unused modules. This OpenCV 5.x tree
requires `geometry` and `flann` transitively. At the function level, the Java
profile retains the SDK/camera helpers' Core and Imgproc methods and
Geometry.getRotationMatrix2D. Unused Java DNN wrappers are not generated. Public
Mat/converter support remains. The linker exports only generated JNI functions,
cv::Exception RTTI, and the C++ imports needed by contours-lib.cpp, allowing
ThinLTO and section garbage collection to remove unused code inside modules.
Release compilation uses -Os, hidden visibility, and stripped symbols. CPU
instruction dispatch stays at OpenCV's defaults.

Darknet support is restored from the three importer files in OpenCV 4.12.0.
Its original BSD/MIT notices are retained. The port checks a size_t-to-int
conversion required by the 5.x shape API and rejects an empty configuration
buffer. File, byte-buffer, and generic readNet Darknet entry points are restored.
The optional OPENCV_DNN_DARKNET_ONLY setting registers the layer types supported
by that importer, retaining YOLO routing, grouping, normalization, convolutions,
pooling, upsampling, detection, and supported activations. This profile is for
Darknet CPU inference. Protobuf, ONNX Runtime, ONNX importers, TFLite/Flatbuffers,
MLAS, and unused acceleration backends are disabled. The exported Java DNN and
ONNX-loading APIs are absent from this profile.

The C++ runtime is shared because the SDK's native library passes Mat objects
across the library boundary. The AAR includes the matching stripped NDK runtime
for each ABI. All OpenCV libraries have 16 KB LOAD alignment; the official NDK
runtime uses 16 KB alignment for arm64-v8a/x86_64 and 4 KB for the 32-bit ABIs.
Android devices with 16 KB pages use the 64-bit libraries. APK ZIP packaging is
verified separately after integrating into the sample app.

Only generated Android source staging is adjusted: NativeCameraView and the
Utils.loadResource image-decoding methods require excluded videoio/imgcodecs and
are omitted. Bitmap/Mat conversion, resource export, Java camera helpers,
OpenCVLoader, and the supported generated bindings remain. Unused OSGi/Kotlin
helpers and duplicate Prefab library copies are excluded. Consumer ProGuard rules
preserve JNI names and fields. This is a usage-specific package, not a complete
OpenCV API distribution. Add new Java/C++ calls in the SDK, rebuild the profile,
and update headers, Java sources, native libraries, notices, and metadata together.

Runtime verification on a connected device or booted emulator:

```sh
export JAVA_HOME="/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home"
python3 platforms/android/custom_aar_smoke.py \
  --aar build-custom-aar/outputs/opencv-custom-5.2.0.aar \
  --sdk "$ANDROID_HOME" --ndk "$ANDROID_NDK_HOME" \
  --output build-custom-aar --serial emulator-5554 \
  --contours-sdk ../contours-ai-android-sdk \
  --apk ../contours-ai-android-sdk/app/build/outputs/apk/debug/app-arm64-v8a-debug.apk
```

The test loads the actual AAR and optionally the integrated contours-lib from the
APK. It checks Mat interoperability, bitmap conversion, resizing, mean/stddev,
rotation, and Darknet inference. It generates a small numeric network and
synthetic weights matching both actual SDK configurations. Production weights
are downloaded at runtime and are not present in this checkout, so these tests
do not establish trained-model accuracy. `--reference /path/to/old/opencv` and
`--reference-ndk /path/to/old/ndk` compare against the original OpenCV 4.12 build
in separate Android processes. `runtime-verification.json` records device page
size, artifact hashes, output sizes, and maximum numeric differences. Runtime
coverage is for the device ABI; ELF and integration builds cover all four ABIs.

The SDK's OpenCV module supplies the native runtime once. The contours-ai AAR
contains its own native library and depends on that OpenCV module. Distribute
both AARs (or their Maven dependencies), and do not combine with OpenCV 4 binaries.

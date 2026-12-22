#!/bin/bash
# Build a stripped OpenCV Android SDK and Java/JNI AAR without ONNX loading.
set -euo pipefail

OPENCV_SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
export ANDROID_NDK_HOME="${ANDROID_NDK_HOME:-$ANDROID_HOME/ndk/28.0.13004108}"
export JAVA_HOME="${JAVA_HOME:-}"
if [ -z "$JAVA_HOME" ] || ! "$JAVA_HOME/bin/java" -version 2>&1 | head -1 | grep -Eq '"17[.\"]'; then
    JAVA_HOME=$(/usr/libexec/java_home -F -v 17 2>/dev/null || true)
    if [ -z "$JAVA_HOME" ]; then
        JAVA_HOME="/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home"
    fi
fi
"$JAVA_HOME/bin/java" -version
export PATH="$JAVA_HOME/bin:$PATH"

BUILD_DIR="${BUILD_DIR:-$OPENCV_SRC/build-custom-android}"
AAR_DIR="${AAR_DIR:-$OPENCV_SRC/build-custom-aar}"
SDK_DIR="$BUILD_DIR/OpenCV-android-sdk"
CONTOURS_SDK="${CONTOURS_SDK:-$(dirname "$OPENCV_SRC")/contours-ai-android-sdk}"
CMAKE="${CMAKE:-$ANDROID_HOME/cmake/3.22.1/bin/cmake}"
NINJA="${NINJA:-$ANDROID_HOME/cmake/3.22.1/bin/ninja}"
export CMAKE_BUILD_PARALLEL_LEVEL="${JOBS:-6}"

python3 - "$ANDROID_NDK_HOME" "$ANDROID_HOME" <<'PY'
import pathlib, re, sys
ndk, sdk = map(pathlib.Path, sys.argv[1:])
props = ndk / 'source.properties'
if not props.is_file() or not re.search(r'^Pkg.Revision\s*=\s*28\.0\.13004108\s*$', props.read_text(), re.M):
    sys.exit(f'Required NDK 28.0.13004108 not found at {ndk}. Install it with sdkmanager "ndk;28.0.13004108" and set ANDROID_NDK_HOME to that directory.')
assert (ndk / 'build/cmake/android.toolchain.cmake').is_file()
assert (sdk / 'platforms/android-35/android.jar').is_file(), 'Install platforms;android-35'
PY
mkdir -p "$BUILD_DIR" "$AAR_DIR"
python3 "$OPENCV_SRC/platforms/android/contours_profile.py" \
    --sdk "$CONTOURS_SDK" --source "$OPENCV_SRC" --ndk "$ANDROID_NDK_HOME" \
    --output "$BUILD_DIR/profile"
python3 - "$SDK_DIR" <<'PY'
import pathlib, shutil, sys
sdk = pathlib.Path(sys.argv[1])
if sdk.exists():
    shutil.rmtree(sdk)  # generated SDK only; preserve per-ABI compilation caches
PY

for abi in arm64-v8a armeabi-v7a x86 x86_64; do
    abi_dir="$BUILD_DIR/$abi"
    echo "Configuring $abi"
    "$CMAKE" -S "$OPENCV_SRC" -B "$abi_dir" -GNinja \
        -DCMAKE_MAKE_PROGRAM="$NINJA" \
        -DCMAKE_TOOLCHAIN_FILE="$ANDROID_NDK_HOME/build/cmake/android.toolchain.cmake" \
        -DANDROID_ABI="$abi" -DANDROID_PLATFORM=android-24 \
        -DANDROID_STL=c++_shared -DANDROID_SUPPORT_FLEXIBLE_PAGE_SIZES=ON \
        -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$SDK_DIR" \
        -DCMAKE_C_FLAGS_RELEASE='-Os -DNDEBUG -ffunction-sections -fdata-sections' \
        -DCMAKE_CXX_FLAGS_RELEASE='-Os -DNDEBUG -ffunction-sections -fdata-sections' \
        -DCMAKE_SHARED_LINKER_FLAGS="-Wl,--gc-sections -Wl,-z,max-page-size=16384 -Wl,--version-script=$BUILD_DIR/profile/opencv.exports" \
        -DENABLE_THIN_LTO=ON -DBUILD_SHARED_LIBS=OFF -DBUILD_FAT_JAVA_LIB=ON \
        -DBUILD_LIST=core,imgproc,dnn,java -DBUILD_JAVA=ON \
        -DOPENCV_JAVA_MODULES_LIST=core,imgproc,geometry \
        -DOPENCV_JAVA_FUNCTIONS_FILE="$BUILD_DIR/profile/java-functions.json" \
        -DOPENCV_DNN_DARKNET_ONLY=ON -DOPENCV_DNN_MLAS=OFF -DOPENCV_DNN_TFLITE=OFF \
        -DBUILD_TESTS=OFF -DINSTALL_TESTS=OFF -DBUILD_PERF_TESTS=OFF \
        -DBUILD_EXAMPLES=OFF -DBUILD_ANDROID_EXAMPLES=OFF -DINSTALL_ANDROID_EXAMPLES=OFF \
        -DBUILD_DOCS=OFF -DBUILD_opencv_apps=OFF -DBUILD_KOTLIN_EXTENSIONS=OFF \
        -DANDROID_SDK="$ANDROID_HOME" -DANDROID_PROJECTS_BUILD_TYPE=GRADLE \
        -DANDROID_COMPILE_SDK_VERSION=35 -DANDROID_TARGET_SDK_VERSION=35 \
        -DANDROID_MIN_SDK_VERSION=24 -DANDROID_GRADLE_JAVA_VERSION=17 \
        -DWITH_PROTOBUF=OFF -DBUILD_PROTOBUF=OFF -DWITH_FLATBUFFERS=OFF \
        -DWITH_JPEG=OFF -DWITH_PNG=OFF -DWITH_TIFF=OFF -DWITH_WEBP=OFF \
        -DWITH_OPENJPEG=OFF -DWITH_JASPER=OFF -DWITH_OPENEXR=OFF \
        -DWITH_AVIF=OFF -DWITH_JPEGXL=OFF \
        -DWITH_IPP=OFF -DWITH_KLEIDICV=OFF -DWITH_TBB=OFF -DWITH_ITT=OFF \
        -DWITH_OPENCL=OFF -DWITH_OPENMP=OFF -DWITH_CUDA=OFF -DWITH_VULKAN=OFF \
        -DWITH_OPENVINO=OFF -DWITH_ONNXRUNTIME=OFF -DWITH_WEBNN=OFF \
        -DWITH_CANN=OFF -DWITH_TIMVX=OFF -DBUILD_WITH_DEBUG_INFO=OFF \
        2>&1 | tee "$BUILD_DIR/configure-$abi.log"
    # Avoid the stock Android AAR target: its helper sources require optional modules.
    "$CMAKE" --build "$abi_dir" --target opencv_java opencv_java_android_source_copy \
        2>&1 | tee "$BUILD_DIR/build-$abi.log"
    "$CMAKE" --install "$abi_dir" --strip 2>&1 | tee "$BUILD_DIR/install-$abi.log"
done

python3 "$OPENCV_SRC/platforms/android/custom_aar.py" package \
    --source "$OPENCV_SRC" --build "$BUILD_DIR" --output "$AAR_DIR" \
    --sdk "$ANDROID_HOME" --ndk "$ANDROID_NDK_HOME"

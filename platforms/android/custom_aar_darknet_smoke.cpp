// Exercise the restored Darknet importer through the same C++ APIs as contours-lib.
#include <jni.h>
#include <opencv2/core.hpp>
#include <opencv2/dnn.hpp>
#include <string>
#include <vector>

extern "C" JNIEXPORT jfloatArray JNICALL Java_OpenCVSmoke_forwardNative(
        JNIEnv* env, jclass, jlong address, jstring cfg, jstring weights,
        jint channels, jint side, jboolean tiny)
{
    const char* cfg_chars = env->GetStringUTFChars(cfg, nullptr);
    const char* weight_chars = env->GetStringUTFChars(weights, nullptr);
    const std::string cfg_path(cfg_chars), weights_path(weight_chars);
    env->ReleaseStringUTFChars(cfg, cfg_chars);
    env->ReleaseStringUTFChars(weights, weight_chars);
    try {
#ifdef OPENCV_REFERENCE4
        const int shape[] = {1, channels, side, side};
        cv::Mat input(4, shape, CV_32F, cv::Scalar(0));
        if (tiny) {
            const float values[] = {-2, 1, 3, -4};
            std::copy(values, values + 4, input.ptr<float>());
        } else {
            float* p = input.ptr<float>();
            const int count = channels * side * side;
            for (int i = 0; i < count; ++i) p[i] = ((i * 17) % 251) / 250.0f;
        }
#else
        (void)channels; (void)side; (void)tiny;
        cv::Mat& input = *reinterpret_cast<cv::Mat*>(address);
#endif
        cv::dnn::Net net = cv::dnn::readNetFromDarknet(cfg_path, weights_path);
        net.setPreferableBackend(cv::dnn::DNN_BACKEND_OPENCV);
        net.setPreferableTarget(cv::dnn::DNN_TARGET_CPU);
        net.setInput(input);
        std::vector<cv::String> names;
        const std::vector<cv::String> layer_names = net.getLayerNames();
        const std::vector<int> outputs = net.getUnconnectedOutLayers();
        for (int id : outputs) names.push_back(layer_names[id - 1]);
        std::vector<cv::Mat> result;
        net.forward(result, names);
        std::vector<float> values;
        for (const cv::Mat& out : result) {
            size_t count = 1;
            for (int i = 0; i < out.dims; ++i) count *= out.size[i];
            const float* p = out.ptr<float>();
            values.insert(values.end(), p, p + count);
        }
        jfloatArray array = env->NewFloatArray(static_cast<jsize>(values.size()));
        env->SetFloatArrayRegion(array, 0, static_cast<jsize>(values.size()), values.data());
        return array;
    } catch (const cv::Exception& e) {
        env->ThrowNew(env->FindClass("java/lang/RuntimeException"), e.what());
        return nullptr;
    }
}

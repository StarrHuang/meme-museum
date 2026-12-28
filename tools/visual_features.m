#import <Foundation/Foundation.h>
#import <Vision/Vision.h>
#import <ImageIO/ImageIO.h>

/// 逐张读取缩略图。保留图像向量，当前图像在本轮循环内释放。
static NSData *descriptor(NSString *path) {
    NSURL *url = [NSURL fileURLWithPath:path];
    CGImageSourceRef source = CGImageSourceCreateWithURL((__bridge CFURLRef)url, NULL);
    if (!source) return nil;
    NSDictionary *options = @{(__bridge NSString *)kCGImageSourceCreateThumbnailFromImageAlways:@YES,
                              (__bridge NSString *)kCGImageSourceCreateThumbnailWithTransform:@YES,
                              (__bridge NSString *)kCGImageSourceThumbnailMaxPixelSize:@384};
    CGImageRef image = CGImageSourceCreateThumbnailAtIndex(source, 0, (__bridge CFDictionaryRef)options);
    CFRelease(source);
    if (!image) return nil;
    VNGenerateImageFeaturePrintRequest *request = [VNGenerateImageFeaturePrintRequest new];
    request.revision = VNGenerateImageFeaturePrintRequestRevision2;
    request.imageCropAndScaleOption = VNImageCropAndScaleOptionScaleFit;
    VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:image options:@{}];
    CGImageRelease(image);
    if (![handler performRequests:@[request] error:nil]) return nil;
    VNFeaturePrintObservation *feature = request.results.firstObject;
    if (feature.elementType != VNElementTypeFloat || feature.elementCount != 768) return nil;
    return feature.data;
}

/// 逐行响应本机审核工具。路径使用 UTF-8，仅处理调用端预检过的文件。
int main(void) {
    char path[8192];
    while (fgets(path, sizeof(path), stdin)) {
        @autoreleasepool {
            path[strcspn(path, "\n")] = 0;
            NSData *data = descriptor([NSString stringWithUTF8String:path]);
            if (!data || data.length != 768 * sizeof(float)) return 2;
            if (fwrite(data.bytes, 1, data.length, stdout) != data.length) return 3;
            fflush(stdout);
        }
    }
    return ferror(stdin) ? 1 : 0;
}

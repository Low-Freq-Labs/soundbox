#ifndef SOUNDBOX_CLOUD_READINESS_H
#define SOUNDBOX_CLOUD_READINESS_H

#include <cerrno>
#include <fcntl.h>
#include <string>
#include <sys/stat.h>
#include <unistd.h>

// Decode-thread admission only, not an integrity proof or a durable cache.
// Read one byte so File Provider errors retain their POSIX meaning instead of
// becoming AVAudioFile's opaque 'wht?' error. Never probe unrelated sources.
template <typename Read, typename Wait>
int sbCloudReadiness(const std::string &path, Read read, Wait wait) {
    if (path.find("/Library/CloudStorage/") == std::string::npos) return 0;
    for (int attempt = 0; ; ++attempt) {
        const int error = read();
        if (error != ENEEDAUTH || attempt == 2) return error;
        if (!wait()) return ECANCELED;
    }
}

inline int sbReadSourceByte(const std::string &path) {
    // A replaced source must not turn decoder admission into a blocking pipe
    // open. Regular aliases remain supported: this is readiness, not identity.
    const int descriptor = ::open(path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (descriptor < 0) return errno;
    struct stat info{};
    int error = 0;
    if (::fstat(descriptor, &info) != 0) {
        error = errno;
    } else if (!S_ISREG(info.st_mode)) {
        error = S_ISDIR(info.st_mode) ? EISDIR : EINVAL;
    } else {
        char byte;
        if (::read(descriptor, &byte, 1) < 0) error = errno ? errno : EIO;
    }
    // Retain the open/read diagnostic; close must not replace provider errno.
    ::close(descriptor);
    return error;
}

#endif

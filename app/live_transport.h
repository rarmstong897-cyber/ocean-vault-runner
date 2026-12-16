// Local LaunchServices channel. Each role pins the other executable and signing leaf.
#include <Foundation/Foundation.h>
#include <Security/Security.h>
#include <err.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#include <CommonCrypto/CommonDigest.h>
extern char **environ;
#define CHECK(x) do { if (!(x)) errx(1,"blocked at %d",__LINE__); } while (0)

static bool peer_ok(int fd) {
    uid_t uid; gid_t gid;
    audit_token_t token, again;
    socklen_t len = sizeof(token);
    if (getpeereid(fd,&uid,&gid) || uid!=getuid() ||
        getsockopt(fd,SOL_LOCAL,LOCAL_PEERTOKEN,&token,&len) || len!=sizeof(token)) return false;
    NSDictionary *attrs = @{(__bridge NSString*)kSecGuestAttributeAudit:
                           [NSData dataWithBytes:&token length:len]};
    SecCodeRef peer = NULL;
    SecRequirementRef requirement = NULL;
    NSString *pinPath = [@BASE "/.live" stringByAppendingPathComponent:@PEER_ID ".pin"];
    struct stat st;
    if(lstat(pinPath.fileSystemRepresentation,&st) || !S_ISREG(st.st_mode) ||
       st.st_uid!=getuid() || (st.st_mode & 077) || st.st_size!=40) return false;
    NSString *pin=[NSString stringWithContentsOfFile:pinPath encoding:NSASCIIStringEncoding error:NULL];
    if (!pin || [pin rangeOfCharacterFromSet:[[NSCharacterSet characterSetWithCharactersInString:@"0123456789abcdef"] invertedSet]].location!=NSNotFound) return false;
    NSString *rule = [NSString stringWithFormat:@"identifier \"" PEER_ID "\" and cdhash H\"%@\"",pin];
    BOOL ok = !SecCodeCopyGuestWithAttributes(NULL,(__bridge CFDictionaryRef)attrs,0,&peer)
        && !SecRequirementCreateWithString((__bridge CFStringRef)rule,0,&requirement)
        && !SecCodeCheckValidity(peer,kSecCSStrictValidate,requirement)
        && !getsockopt(fd,SOL_LOCAL,LOCAL_PEERTOKEN,&again,&len)
        && len==sizeof(token) && !memcmp(&again,&token,len);
    if (requirement) CFRelease(requirement);
    if (peer) CFRelease(peer);
    return ok;
}
static int local(const char *path, struct sockaddr_un *addr) {
    size_t n = strlen(path);
    if (path[0] != '/' || n >= sizeof(addr->sun_path)) errx(2, "socket path invalid");
    memset(addr, 0, sizeof(*addr));
    addr->sun_family = AF_UNIX;
    memcpy(addr->sun_path, path, n + 1);
    addr->sun_len = SUN_LEN(addr);
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0 || fcntl(fd, F_SETFD, FD_CLOEXEC)) err(2, "socket");
    return fd;
}
static void exact(int fd, void *data, size_t n, bool sending) {
    uint8_t *p = data;
    while (n) {
        ssize_t k = sending ? write(fd, p, n) : read(fd, p, n);
        if (k <= 0) errx(2, "short channel frame");
        p += k; n -= (size_t)k;
    }
}
static void eof(int fd) {
    uint8_t x;
    if (read(fd, &x, 1) != 0) errx(2, "unexpected channel frame");
}

static NSString *hex(const unsigned char *bytes, size_t n) {
    NSMutableString *s = [NSMutableString string];
    for (size_t i=0;i<n;i++) [s appendFormat:@"%02x",bytes[i]];
    return s;
}
static NSString *sha(NSData *data) {
    unsigned char h[32];
    CC_SHA256(data.bytes,(CC_LONG)data.length,h);
    return hex(h,sizeof h);
}
static NSData *encode(NSDictionary *dict) {
    NSData *data=[NSJSONSerialization dataWithJSONObject:dict options:NSJSONWritingSortedKeys error:NULL];
    CHECK(data && data.length>0 && data.length<=16384);
    return data;
}
static NSDictionary *parse(NSData *data) {
    CHECK(data.length && data.length<=16384);
    id obj=[NSJSONSerialization JSONObjectWithData:data options:0 error:NULL];
    CHECK([obj isKindOfClass:NSDictionary.class]);
    return obj;
}
static void send_frame(int fd, NSData *data) {
    uint32_t len=(uint32_t)data.length;
    exact(fd,&len,4,true);
    exact(fd,(void *)data.bytes,len,true);
    CHECK(!shutdown(fd,SHUT_WR));
}
static NSData *receive_frame(int fd) {
    uint32_t len=0;
    exact(fd,&len,4,false);
    CHECK(len && len<=16384);
    NSMutableData *buf=[NSMutableData dataWithLength:len];
    exact(fd,buf.mutableBytes,len,false);
    eof(fd);
    return buf;
}

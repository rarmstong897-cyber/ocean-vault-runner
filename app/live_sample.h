// One catalog identity per trial. No directory listing or filename input from a caller.
#define REQUIRE CHECK
#include "m4a.h"
#undef REQUIRE
static NSString *identity(struct stat *s) {
    long long v[]={s->st_dev,(long long)s->st_ino,s->st_birthtimespec.tv_sec,s->st_birthtimespec.tv_nsec,
        s->st_mtimespec.tv_sec,s->st_mtimespec.tv_nsec,s->st_ctimespec.tv_sec,s->st_ctimespec.tv_nsec,
        s->st_size,s->st_mode,s->st_nlink,s->st_uid,s->st_flags};
    return sha([NSData dataWithBytes:v length:sizeof v]);
}
static void save(int dir,const char *name,NSData *data) {
    int fd=openat(dir,name,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW_ANY,0600);
    CHECK(fd>=0 && write(fd,data.bytes,data.length)==(ssize_t)data.length && !fsync(fd) && !close(fd));
}
static NSDictionary *sample(int root,struct stat *dir,NSDictionary *r,NSDictionary *item) {
    long deadline=[r[@"end"] longValue];
    CHECK(deadline>time(NULL) && deadline<=time(NULL)+900);
    NSString *op=r[@"op"];
    const char *name=[item[@"name"] fileSystemRepresentation];
    struct stat s,again;
    if(fstatat(root,name,&s,AT_SYMLINK_NOFOLLOW)) {
        if(errno==ENOENT && [op isEqual:@"observe"]) return @{@"status":@"pending"};
        return @{@"status":@"blocked"};
    }
    CHECK(S_ISREG(s.st_mode) && s.st_nlink==1 && s.st_uid==getuid() && s.st_dev==dir->st_dev);
    if((s.st_flags&SF_DATALESS) || s.st_size==0) return @{@"status":@"pending"};
    if(s.st_size>32*1024*1024 || [item[@"duration"] doubleValue]>14400)
        return @{@"status":@"oversize"};
    NSString *sig=identity(&s);
    if([op isEqual:@"observe"]) return @{@"status":@"observed",@"sig":sig};
    CHECK(([op isEqual:@"hash"] || [op isEqual:@"publish"]) && [r[@"sig"] isEqual:sig]);
    int fd=openat(root,name,READONLY|O_SHLOCK);
    CHECK(fd>=0 && !fstat(fd,&again) && [identity(&again) isEqual:sig]);
    finalized(fd,s.st_size);
    NSMutableData *audio=[NSMutableData dataWithLength:(NSUInteger)s.st_size];
    CHECK(read(fd,audio.mutableBytes,audio.length)==s.st_size);
    char extra;
    CHECK(read(fd,&extra,1)==0);
    NSString *digest=sha(audio);
    finalized(fd,s.st_size);
    CHECK(!fstat(fd,&again) && [identity(&again) isEqual:sig] &&
          !fstatat(root,name,&again,AT_SYMLINK_NOFOLLOW) && [identity(&again) isEqual:sig] &&
          !fstatat(AT_FDCWD,STORE,&again,AT_SYMLINK_NOFOLLOW_ANY) &&
          again.st_dev==dir->st_dev && again.st_ino==dir->st_ino &&
          time(NULL)<deadline && time(NULL)<[r[@"until"] longValue]);
    if([op isEqual:@"hash"]) return @{@"status":@"hashed",@"digest":digest};
    CHECK([r[@"digest"] isEqual:digest]);
    int state=open(STATE,READONLY|O_DIRECTORY);
    int dst=openat(state,[r[@"trial"] fileSystemRepresentation],READONLY|O_DIRECTORY);
    CHECK(dst>=0 && !fstat(dst,&again) && again.st_uid==getuid() && (again.st_mode&07777)==0700);
    NSData *receipt=encode(@{@"trial":r[@"trial"],@"key":item[@"key"],@"stamp":item[@"stamp"],
                             @"digest":digest,@"end":@(deadline),@"scope":@SCOPE});
    save(dst,"copy.part",audio);
    save(dst,"receipt",receipt);
    CHECK(!fstatat(root,name,&again,AT_SYMLINK_NOFOLLOW) && [identity(&again) isEqual:sig] &&
          !fstat(fd,&again) && [identity(&again) isEqual:sig] && time(NULL)<deadline &&
          time(NULL)<[r[@"until"] longValue] &&
          !renameatx_np(dst,"copy.part",dst,"sample.m4a",RENAME_EXCL));
    return @{@"status":@"collected",@"receipt":sha(receipt)};
}

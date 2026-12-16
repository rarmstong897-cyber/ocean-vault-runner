// Fixed-source, bounded RPC. No shell, directory enumeration or old pull route.
#include "live_transport.h"
#define STATE BASE "/.live"
#ifdef LAB
#define STORE BASE "/Recordings"
#else
#ifndef REVIEWED_LIVE
#error "explicit live build required"
#endif
#define STORE OV_STORE
#endif
#define SCOPE "ov2:" STORE
#define READONLY (O_RDONLY|O_NOFOLLOW_ANY|O_NONBLOCK|O_CLOEXEC)
static NSDictionary *ticket(void) {
    int dir=open(STATE,READONLY|O_DIRECTORY);
    struct stat st;
    CHECK(dir>=0 && !fstat(dir,&st) && st.st_uid==getuid() && (st.st_mode&07777)==0700);
    int fd=openat(dir,"request",READONLY);
    CHECK(fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_nlink==1 &&
          st.st_uid==getuid() && (st.st_mode&07777)==0600 && st.st_size>0 && st.st_size<=8192);
    NSMutableData *data=[NSMutableData dataWithLength:(NSUInteger)st.st_size];
    CHECK(read(fd,data.mutableBytes,data.length)==st.st_size && !close(fd) && !close(dir));
    NSDictionary *r=parse(data);
    long expiry=[r[@"until"] longValue];
    CHECK(expiry>time(NULL) && expiry<=time(NULL)+30 && [r[@"trial"] length]==32 &&
          [r[@"trial"] rangeOfCharacterFromSet:[[NSCharacterSet characterSetWithCharactersInString:@"0123456789abcdef"] invertedSet]].location==NSNotFound);
    return r;
}
#ifdef COLLECTOR
#include <sqlite3.h>
#undef CHECK
#define CHECK(x) do { if (!(x)) @throw @{@"status":@"blocked",@"file":@(__FILE_NAME__),@"line":@(__LINE__)}; } while(0)
#include "catalog.h"
#include "live_sample.h"
static NSDictionary *collect(NSDictionary *r) {
    int root=open(STORE,READONLY|O_DIRECTORY);
    if(root<0) return @{@"status":@"source-unavailable",@"errno":@(errno)};
    struct stat st;
    CHECK(!fstat(root,&st) && st.st_uid==getuid() && !(st.st_mode&0022));
    struct stat dbstat;
    if(fstatat(root,"CloudRecordings.db",&dbstat,AT_SYMLINK_NOFOLLOW))
        return @{@"status":@"catalog-unavailable",@"errno":@(errno)};
    CHECK(S_ISREG(dbstat.st_mode) && dbstat.st_uid==getuid());
    sqlite3 *db=NULL;
    int rc=sqlite3_open_v2(STORE "/CloudRecordings.db",&db,SQLITE_OPEN_READONLY|SQLITE_OPEN_NOFOLLOW,NULL);
    if(rc!=SQLITE_OK) return @{@"status":@"catalog-denied",@"code":@(rc)};
    CHECK(sqlite3_db_readonly(db,"main")==1 &&
          sqlite3_exec(db,"PRAGMA query_only=ON; PRAGMA trusted_schema=OFF;",NULL,NULL,NULL)==SQLITE_OK);
    CHECK(sqlite3_exec(db,"BEGIN",NULL,NULL,NULL)==SQLITE_OK);
    NSString *catalog=[NSString stringWithFormat:@"%d-%llu-%llu",st.st_dev,st.st_ino,dbstat.st_ino];
    NSString *op=r[@"op"];
    if([op isEqual:@"start"]) return @{@"status":@"armed",@"cursor":@(latest(db)),@"catalog":catalog,@"start":@(time(NULL))};
    CHECK([catalog isEqual:r[@"catalog"]]);
    long key=[r[@"key"] longValue], start=[r[@"start"] longValue];
    if([op isEqual:@"next"]){
        long cursor=[r[@"cursor"] longValue];
        CHECK(cursor>=0 && start>0 && start<=time(NULL));
        key=nextKey(db,cursor);
        if(!key) return @{@"status":@"idle"};
        NSDictionary *item=row(db,key);
        if(!item) return @{@"status":@"pending",@"key":@(key)};
        if([item[@"stamp"] longValue]<=start) return @{@"status":@"skip",@"key":@(key)};
        return @{@"status":@"new",@"key":@(key),@"stamp":item[@"stamp"]};
    }

    CHECK(key>0 && start>0 && key>[r[@"cursor"] longValue]);
    NSDictionary *item=row(db,key);
    CHECK(item && [item[@"stamp"] isEqual:r[@"stamp"]] && [item[@"stamp"] longValue]<=time(NULL) &&
          [item[@"stamp"] longValue]>start);
    return sample(root,&st,r,item);
}
#undef CHECK
#define CHECK(x) do { if (!(x)) errx(1,"blocked at %d",__LINE__); } while (0)
#endif
int main(int argc,char **argv) {
    @autoreleasepool {
        umask(077);
        signal(SIGPIPE,SIG_IGN);
        alarm(20);
        CHECK(getuid()!=0 && geteuid()==getuid());
        struct sockaddr_un addr;
        NSDictionary *r=ticket();
#ifdef COLLECTOR
        CHECK(argc==3 && !strcmp(argv[1],"client"));
        int fd=local(argv[2],&addr);
        CHECK(!connect(fd,(struct sockaddr*)&addr,addr.sun_len) && peer_ok(fd));
        NSData *wire=receive_frame(fd);
        NSDictionary *request=parse(wire);
        CHECK([request[@"scope"] isEqual:@SCOPE] && [request[@"ticket"] isEqual:r] &&
              [request[@"nonce"] length]==64 && [r[@"until"] longValue]>time(NULL));
        NSDictionary *result=nil;
        @try { result=collect(r); }
        @catch(NSDictionary *failure) { result=failure; }
        CHECK([r[@"until"] longValue]>time(NULL));
        send_frame(fd,encode(@{@"bound":sha(wire),@"result":result}));
#else
        (void)argv;
        CHECK(argc==1);
        unsigned char nonce[32];
        arc4random_buf(nonce,sizeof nonce);
        NSString *socketPath=[@STATE stringByAppendingFormat:@"/s-%@",hex(nonce,8)];
        int s=local(socketPath.fileSystemRepresentation,&addr);
        CHECK(!bind(s,(struct sockaddr*)&addr,addr.sun_len) && !listen(s,1));
        pid_t child;
        char *a[]={"/usr/bin/open","-g","-n","-a",APP_PATH,"--args","client",(char*)socketPath.fileSystemRepresentation,NULL};
        CHECK(!posix_spawn(&child,a[0],NULL,NULL,a,environ));
        int fd=accept(s,NULL,NULL);
        unlink(socketPath.fileSystemRepresentation);
        CHECK(fd>=0 && peer_ok(fd));
        NSData *wire=encode(@{@"scope":@SCOPE,@"nonce":hex(nonce,32),@"ticket":r});
        send_frame(fd,wire);
        NSDictionary *reply=parse(receive_frame(fd));
        CHECK([reply[@"bound"] isEqual:sha(wire)] && [r[@"until"] longValue]>time(NULL));
        NSData *body=encode(reply[@"result"]);
        CHECK(write(1,body.bytes,body.length)==(ssize_t)body.length);
#endif
        return 0;
    }
}

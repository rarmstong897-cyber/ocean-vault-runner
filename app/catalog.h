// ROWID is the table b-tree key. Seek its right edge once, never sort or walk older rows.
static long latest(sqlite3 *db) {
    sqlite3_stmt *q=NULL;
    CHECK(sqlite3_prepare_v2(db,"SELECT rowid FROM ZCLOUDRECORDING ORDER BY rowid DESC LIMIT 1",-1,&q,NULL)==SQLITE_OK);
    int rc=sqlite3_step(q);
    CHECK(rc==SQLITE_ROW || rc==SQLITE_DONE);
    long key=rc==SQLITE_ROW ? (long)sqlite3_column_int64(q,0) : 0;
    CHECK(!sqlite3_stmt_status(q,SQLITE_STMTSTATUS_FULLSCAN_STEP,0) &&
          !sqlite3_stmt_status(q,SQLITE_STMTSTATUS_SORT,0));
    sqlite3_finalize(q);
    return key;
}
static NSDictionary *row(sqlite3 *db,long key) {
    sqlite3_stmt *q=NULL;
    const char *sql="SELECT ZPATH,ZDATE,ZDURATION "
                    "FROM ZCLOUDRECORDING WHERE rowid=?1";
    CHECK(sqlite3_prepare_v2(db,sql,-1,&q,NULL)==SQLITE_OK && sqlite3_bind_int64(q,1,key)==SQLITE_OK);
    if(sqlite3_step(q)!=SQLITE_ROW) {
        sqlite3_finalize(q);
        return nil;
    }
    const unsigned char *v=sqlite3_column_text(q,0);
    NSString *path=v ? @((const char *)v) : @"";
    long stamp=(long)sqlite3_column_double(q,1)+978307200;
    double duration=sqlite3_column_double(q,2);
    sqlite3_finalize(q);
    if([path hasPrefix:@"file://"]) path=[NSURL URLWithString:path].path;
    if([path hasPrefix:@STORE "/"]) path=[path substringFromIndex:[@STORE "/" length]];
    if(!path.length || ![path isEqual:path.lastPathComponent] || ![path.pathExtension.lowercaseString isEqual:@"m4a"]) return nil;
    return @{@"name":path,@"key":@(key),@"stamp":@(stamp),@"duration":@(duration)};
}

// Range seek strictly above the committed cursor. No offset or history fallback.
static long nextKey(sqlite3 *db,long cursor) {
    sqlite3_stmt *q=NULL;
    CHECK(sqlite3_prepare_v2(db,"SELECT rowid FROM ZCLOUDRECORDING WHERE rowid>?1 ORDER BY rowid LIMIT 1",-1,&q,NULL)==SQLITE_OK);
    CHECK(sqlite3_bind_int64(q,1,cursor)==SQLITE_OK);
    int rc=sqlite3_step(q);
    CHECK(rc==SQLITE_ROW || rc==SQLITE_DONE);
    long key=rc==SQLITE_ROW ? (long)sqlite3_column_int64(q,0) : 0;
    CHECK(!sqlite3_stmt_status(q,SQLITE_STMTSTATUS_FULLSCAN_STEP,0) &&
          !sqlite3_stmt_status(q,SQLITE_STMTSTATUS_SORT,0));
    sqlite3_finalize(q);
    return key;
}

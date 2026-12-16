// Reject unfinished/fragmented containers. This checks top-level framing only.
// Full media probe and decoding belong to the unprivileged stage.
static void finalized(int fd, off_t size) {
    bool moov = false, mdat = false;
    unsigned boxes = 0;
    for (off_t pos = 0; pos < size;) {
        unsigned char h[8];
        REQUIRE(++boxes <= 1024 && pread(fd, h, 8, pos) == 8);
        uint64_t n = ((uint32_t)h[0]<<24) | (h[1]<<16) | (h[2]<<8) | h[3];
        // ISO BMFF largesize. The 64-bit size includes the 16-byte header.
        unsigned header = 8;
        if (n == 1) {
            unsigned char large[8];
            REQUIRE(size-pos >= 16 && pread(fd,large,8,pos+8)==8);
            n = 0;
            for (int i=0;i<8;i++) n = (n<<8) | large[i];
            header = 16;
        }
        REQUIRE(n >= header && n <= (uint64_t)(size-pos) && (pos || !memcmp(h+4,"ftyp",4)));
        if (!memcmp(h+4,"moov",4)) { REQUIRE(!moov && n > header); moov = true; }
        if (!memcmp(h+4,"mdat",4)) { REQUIRE(!mdat && n > header); mdat = true; }
        REQUIRE(memcmp(h+4,"moof",4));
        pos += n;
    }
    REQUIRE(moov && mdat);
}

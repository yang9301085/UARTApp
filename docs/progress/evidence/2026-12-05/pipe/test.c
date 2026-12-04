
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
#include "uart.h"

static void fail(const char *what) { perror(what); exit(2); }
static double elapsed_ms(struct timespec a, struct timespec b) {
    return (b.tv_sec-a.tv_sec)*1000.0 + (b.tv_nsec-a.tv_nsec)/1000000.0;
}
int main(void) {
    int fds[2];
    alarm(5);
    if (pipe(fds) < 0) fail("pipe");
    for (int i=0; i<2; ++i) {
        int flags=fcntl(fds[i], F_GETFL);
        if (flags < 0 || fcntl(fds[i], F_SETFL, flags | O_NONBLOCK) < 0)
            fail("fcntl");
    }
    char buf[4096]={0};
    size_t filled=0;
    for (size_t chunk=sizeof(buf); ; ) {
        ssize_t n=write(fds[1], buf, chunk);
        if (n>0) { filled+=(size_t)n; continue; }
        if (n<0 && errno==EINTR) continue;
        if (n<0 && (errno==EAGAIN || errno==EWOULDBLOCK)) {
            if (chunk>1) { chunk=1; continue; }
            break;
        }
        fail("fill pipe");
    }
    struct pollfd pfd={.fd=fds[1], .events=POLLOUT};
    int ready=poll(&pfd, 1, 0);
    printf("filled_bytes=%zu; immediate_poll=%d; revents=0x%x\n",
           filled, ready, (unsigned)pfd.revents);
    if (filled==0 || ready!=0) return 1;
    int timeouts[]={0,100};
    int failed=0;
    for (size_t i=0; i<sizeof(timeouts)/sizeof(timeouts[0]); ++i) {
        struct timespec start,end;
        if (clock_gettime(CLOCK_MONOTONIC,&start)<0) fail("clock start");
        errno=0;
        ssize_t n=uart_send(fds[1], "X", 1, timeouts[i]);
        int saved_errno=errno;
        if (clock_gettime(CLOCK_MONOTONIC,&end)<0) fail("clock end");
        double ms=elapsed_ms(start,end);
        int ok=n==-1 && saved_errno==ETIMEDOUT &&
               ms>=timeouts[i] && ms<timeouts[i]+200.0;
        printf("timeout_ms=%d return=%zd errno=%d ETIMEDOUT=%d elapsed_ms=%.3f %s\n",
               timeouts[i], n, saved_errno, ETIMEDOUT, ms, ok ? "PASS":"FAIL");
        if (!ok) failed=1;
    }
    size_t drained=0;
    for (;;) {
        ssize_t n=read(fds[0],buf,sizeof(buf));
        if (n>0) { drained+=(size_t)n; continue; }
        if (n<0 && errno==EINTR) continue;
        if (n<0 && (errno==EAGAIN || errno==EWOULDBLOCK)) break;
        fail("drain pipe");
    }
    printf("drained_bytes=%zu; no_extra_bytes=%s\n",drained,
           drained==filled ? "PASS":"FAIL");
    if (drained!=filled) failed=1;
    if (close(fds[0])<0) fail("close read");
    if (close(fds[1])<0) fail("close write");
    return failed;
}

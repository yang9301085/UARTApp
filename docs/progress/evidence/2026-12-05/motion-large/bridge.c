
#include <errno.h>
#include <string.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include "uart.h"
static struct termios saved;
int probe_open(void) {
    uart_cfg_t cfg={.baud=1000000,.data_bits=8,.parity='N',.stop_bits=1,.flow=FLOW_NONE};
    int fd=uart_open("/dev/ttyS9",&cfg,&saved);
    if (fd<0) return -1;
    if (ioctl(fd,TIOCEXCL)<0) {
        int e=errno;
        tcsetattr(fd,TCSANOW,&saved);
        close(fd);
        errno=e;
        return -1;
    }
    return fd;
}
int probe_close(int fd) {
    int e=0;
    struct termios check;
    if (tcsetattr(fd,TCSANOW,&saved)<0) e=errno;
    else if (tcgetattr(fd,&check)<0) e=errno;
    else if (check.c_iflag!=saved.c_iflag || check.c_oflag!=saved.c_oflag ||
             check.c_cflag!=saved.c_cflag || check.c_lflag!=saved.c_lflag ||
             cfgetispeed(&check)!=cfgetispeed(&saved) ||
             cfgetospeed(&check)!=cfgetospeed(&saved) ||
             memcmp(check.c_cc,saved.c_cc,NCCS)!=0) e=EIO;
    if (ioctl(fd,TIOCNXCL)<0 && !e) e=errno;
    if (close(fd)<0 && !e) e=errno;
    errno=e;
    return e ? -1:0;
}

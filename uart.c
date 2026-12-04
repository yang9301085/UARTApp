#include <fcntl.h>
#include <termios.h>
#include <unistd.h>
#include <errno.h>
#include <limits.h>
#include <time.h>
#include <poll.h>
#include "uart.h"

int uart_open(const char *dev, const uart_cfg_t *prag,
              struct termios *saved_tio)
{
    if (prag == NULL || saved_tio == NULL) {
        errno = EINVAL;
        return -1;
    }

    if (prag->data_bits!=8 || 
        prag->stop_bits!=1 || 
        prag->flow!=FLOW_NONE ||  
        prag->parity!='N')
    {
        errno = EINVAL;
        return -1;
    }
    

    speed_t speed;

    switch (prag->baud){
        case 115200:{
            speed=B115200;
            break;
        }
        case 1000000:{
            speed=B1000000;
            break;
        }
        default:{
            errno = EINVAL;
            return -1;
        }
    }

    int fd = open(dev, O_RDWR | O_NOCTTY | O_NONBLOCK);

    if (fd < 0) {
        return -1;
    }

    if (tcgetattr(fd, saved_tio) < 0)
    {
        int saved_errno = errno;
        close(fd);
        errno = saved_errno;
        return -1;
    }

    struct termios new_tio = *saved_tio;

    cfmakeraw(&new_tio);

    if (cfsetispeed(&new_tio, speed) < 0)
    {
        int saved_errno = errno;
        close(fd);
        errno = saved_errno;
        return -1;
    }
    if (cfsetospeed(&new_tio, speed) < 0)
    {
        int saved_errno = errno;
        close(fd);
        errno = saved_errno;
        return -1;
    }

    new_tio.c_cflag|=CLOCAL | CREAD;
    new_tio.c_cflag &= ~(CSIZE | PARENB | CSTOPB | CRTSCTS);
    new_tio.c_cflag |= CS8;

    new_tio.c_iflag&=~(IXON | IXOFF | IXANY);

    if (tcsetattr(fd, TCSANOW, &new_tio) < 0)
    {
        int saved_errno = errno;
        close(fd);
        errno = saved_errno;
        return -1;
    }

    return fd;
}

ssize_t uart_send(int fd, const void *buf, size_t len, int timeout_ms)
{
    if(fd<0)
    {
        errno = EBADF;
        return -1;
    }
    if (timeout_ms<0)
    {
        errno = EINVAL;
        return -1;
    }
    if (len>SSIZE_MAX)
    {
        errno = EINVAL;
        return -1;
    }
    if (len==0)
    {
        return 0;
    }
    if (buf==NULL)
    {
        errno = EINVAL;
        return -1;
    }

    const unsigned char * data=buf;
    size_t sent=0;

    struct pollfd pfd = {
        .fd = fd,
        .events = POLLOUT,
        .revents = 0
    };
    
    struct timespec deadline;
    if (clock_gettime(CLOCK_MONOTONIC, &deadline) < 0) {
        return -1;
    }
    deadline.tv_sec += timeout_ms / 1000;
    deadline.tv_nsec += (timeout_ms % 1000) * 1000000L;
    if (deadline.tv_nsec >= 1000000000L)
    {
        deadline.tv_sec += 1;
        deadline.tv_nsec -= 1000000000L;
    }
    int firstTryFlag=1;
    while (sent < len)
    {

        struct timespec now;
        if (clock_gettime(CLOCK_MONOTONIC, &now) < 0)return -1;

        long long remaining_ns = (
                (long long)deadline.tv_sec -
                now.tv_sec
            ) *
            1000000000LL + (
                deadline.tv_nsec -
                now.tv_nsec
            );
        int wait_ms = 0;
        if (remaining_ns > 0)
        {
            wait_ms = (int)((remaining_ns + 999999LL) / 1000000LL);
        }

        if (firstTryFlag==0&&remaining_ns <= 0)
        {
            errno=ETIMEDOUT;
            return -1;
        }
        firstTryFlag=0;

        int pollStatus = -1;
        ssize_t writeResult = 0;
        pollStatus = poll(&pfd, 1, wait_ms);
        if (pollStatus > 0)
        {
            if (pfd.revents & POLLNVAL)
            {
                errno = EBADF;
                return -1;
            }

            if (pfd.revents & (POLLERR | POLLHUP))
            {
                errno = EIO;
                return -1;
            }

            if (pfd.revents & POLLOUT)
            {
                writeResult = write(fd, data + sent, len - sent);
                if (writeResult > 0)
                {
                    sent += writeResult;
                    if (sent == len)return sent;
                }
                else if (writeResult < 0)
                {
                    if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK)
                    {
                        /* retry */
                    }
                    else
                    {
                        return -1;
                    }
                }else{
                    errno=EIO;
                    return -1;
                }
            }//if (pfd.revents & POLLOUT)_End

        }//if (pollStatus > 0)_End
        else if (pollStatus == 0)
        {
            errno = ETIMEDOUT;
            return -1;
        }
        else
        {
            if (errno == EINTR)
            {
                continue;
            }

            return -1;
        }
    }//while (sent < len)_End

    return -1;
}

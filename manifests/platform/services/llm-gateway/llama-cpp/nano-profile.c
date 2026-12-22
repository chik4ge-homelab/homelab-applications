// Temporary CUDA activity trace. Record only device operations, never model inputs.
#include <cupti.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static FILE *logfile;
static uint64_t CUPTIAPI timestamp(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec*1000000000 + ts.tv_nsec;
}
static void CUPTIAPI allocate(uint8_t **buf, size_t *bytes, size_t *limit) {
    *bytes = 1024*1024;
    *buf = malloc(*bytes);
    *limit = 0;
}
static void CUPTIAPI collect(CUcontext ctx, uint32_t stream, uint8_t *buf, size_t size, size_t valid) {
    CUpti_Activity *record;
    flockfile(logfile);
    if (ftell(logfile) < 268435456) {
        while (cuptiActivityGetNextRecord(buf, valid, &record) == CUPTI_SUCCESS) {
            if (record->kind == CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL) {
                const CUpti_ActivityKernel10 *k = (const void *)record;
                fprintf(logfile,"%lu %lu 0 %.128s\n",k->start,k->end,k->name);
            } else if (record->kind == CUPTI_ACTIVITY_KIND_MEMCPY) {
                const CUpti_ActivityMemcpy6 *m = (const void *)record;
                fprintf(logfile,"%lu %lu %lu copy%u\n",m->start,m->end,m->bytes,m->copyKind);
            }
        }
    }
    size_t dropped = 0;
    cuptiActivityGetNumDroppedRecords(ctx,stream,&dropped);
    if (dropped) fprintf(stderr,"profile dropped %zu\n",dropped);
    fflush(logfile);
    funlockfile(logfile);
    free(buf);
}
int InitializeInjection(void) {
    logfile = fopen("/tmp/nano-activity","w");
    if (!logfile) return 0;
    size_t pool = 2, len = sizeof(pool);
    cuptiActivitySetAttribute(CUPTI_ACTIVITY_ATTR_DEVICE_BUFFER_PRE_ALLOCATE_VALUE,&len,&pool);
    cuptiActivitySetAttribute(CUPTI_ACTIVITY_ATTR_DEVICE_BUFFER_POOL_LIMIT,&len,&pool);
    CUptiResult r = cuptiActivityRegisterTimestampCallback(timestamp);
    if (!r) r = cuptiActivityRegisterCallbacks(allocate,collect);
    if (!r) r = cuptiActivityEnable(CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL);
    if (!r) r = cuptiActivityEnable(CUPTI_ACTIVITY_KIND_MEMCPY);
    if (!r) r = cuptiActivityFlushPeriod(500);
    fprintf(stderr,"Nano profile CUPTI status=%d\n",r);
    return !r;
}

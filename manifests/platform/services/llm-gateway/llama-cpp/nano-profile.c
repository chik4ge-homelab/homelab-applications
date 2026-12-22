// Temporary CUDA activity trace. Record only device operations, never model inputs.
#include <cupti.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <pthread.h>
#include <unistd.h>

static FILE *logfile;
static uint64_t CUPTIAPI timestamp(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec*1000000000 + ts.tv_nsec;
}
static void CUPTIAPI allocate(uint8_t **buf, size_t *bytes, size_t *limit) {
    static int once;
    if (!once++) fprintf(stderr,"CUPTI requested buffer\n");
    *bytes = 256*1024;
    *buf = malloc(*bytes);
    *limit = 0;
}
static void CUPTIAPI collect(CUcontext ctx, uint32_t stream, uint8_t *buf, size_t size, size_t valid) {
    CUpti_Activity *record = NULL;
    static int once;
    if (!once++) fprintf(stderr,"CUPTI received %zu bytes\n",valid);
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
static void *flush(void *unused) {
    for (int i=0; i<900; ++i) {
        sleep(1);
        CUptiResult r=cuptiActivityFlushAll(0);
        if (i==1 || r) fprintf(stderr, "CUPTI flush=%d last=%d\n",r,cuptiGetLastError());
        if (r) break;
    }
    return NULL;
}
static CUpti_SubscriberHandle sub;
static void CUPTIAPI callback(void *user, CUpti_CallbackDomain domain, CUpti_CallbackId id, const void *data) {
    static int once;
    if (!once++) fprintf(stderr,"CUPTI context created\n");
}
int InitializeInjection(void) {
    logfile = fopen("/tmp/nano-activity","w");
    if (!logfile) return 0;
    CUptiResult substatus = cuptiSubscribe(&sub,callback,NULL);
    if (!substatus) substatus=cuptiEnableCallback(1,sub,CUPTI_CB_DOMAIN_RESOURCE,CUPTI_CBID_RESOURCE_CONTEXT_CREATED);
    fprintf(stderr,"CUPTI subscriber=%d\n",substatus);
    CUptiResult r = cuptiActivityRegisterCallbacks(allocate,collect);
    if (!r) r = cuptiActivityEnable(CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL);
    if (!r) r = cuptiActivityEnable(CUPTI_ACTIVITY_KIND_MEMCPY);
    if (!r) r = cuptiActivityEnable(CUPTI_ACTIVITY_KIND_RUNTIME);
    fprintf(stderr,"Nano profile CUPTI status=%d clock=%ld cupti=",r,timestamp());
    uint64_t ns=0;
    cuptiGetTimestamp(&ns);
    fprintf(stderr,"%lu\n",ns);
    pthread_t t;
    if (!r && !pthread_create(&t,NULL,flush,NULL)) pthread_detach(t);
    return 1;
}

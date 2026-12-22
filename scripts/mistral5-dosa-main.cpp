#include <cstring>
int llama_server(int, char **);
int dosa_smoke();
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--test-dosa")) return dosa_smoke();
    return llama_server(argc,argv);
}

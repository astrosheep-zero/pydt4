#include <Python.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    const char *status_path = NULL;
    int used = 1;
    while (used < argc) {
        if (strncmp(argv[used], "--output=", 9) == 0) {
            if (!freopen(argv[used] + 9, "a+", stdout)) return 2;
            if (!freopen(argv[used] + 9, "a+", stderr)) return 2;
        } else if (strncmp(argv[used], "--status=", 9) == 0) {
            status_path = argv[used] + 9;
        } else if (strncmp(argv[used], "--chdir=", 8) == 0) {
            if (chdir(argv[used] + 8)) return 2;
        } else break;
        used++;
    }
    for (int i = 1; i + used - 1 < argc; i++) argv[i] = argv[i + used - 1];
    argc -= used - 1;
    int status = Py_BytesMain(argc, argv);
    if (status_path) {
        FILE *file = fopen(status_path, "w");
        if (file) { fprintf(file, "%d\n", status); fclose(file); }
    }
    return status;
}

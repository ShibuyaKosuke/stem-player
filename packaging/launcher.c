/* Stem Player.app の起動用プログラム。
   アプリの中に入れた Python（Contents/Resources/python）で、アプリの中の app.py を起動する。
   受け取った引数（--serve など）は、そのまま app.py に渡す。 */
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* パスの最後の要素を取り除く（"/a/b/c" → "/a/b"） */
static void parent(char *path) {
    char *slash = strrchr(path, '/');
    if (slash) *slash = '\0';
}

int main(int argc, char *argv[]) {
    char exe[PATH_MAX], contents[PATH_MAX];
    uint32_t size = sizeof(exe);
    if (_NSGetExecutablePath(exe, &size) != 0 || !realpath(exe, contents)) {
        fprintf(stderr, "Stem Player: 起動用プログラムの場所が分かりません\n");
        return 1;
    }
    parent(contents);  /* .../Contents/MacOS */
    parent(contents);  /* .../Contents */

    char python[PATH_MAX], script[PATH_MAX];
    snprintf(python, sizeof(python), "%s/Resources/python/bin/python3", contents);
    snprintf(script, sizeof(script), "%s/Resources/app/app.py", contents);

    /* 署名したアプリの中身を書き換えないよう、.pyc を書かない（作るときにまとめて作ってある）。
       利用者の site-packages も読まない */
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    setenv("PYTHONNOUSERSITE", "1", 1);
    unsetenv("PYTHONHOME");
    unsetenv("PYTHONPATH");

    char **args = calloc((size_t)argc + 2, sizeof(char *));
    if (!args) return 1;
    args[0] = python;
    args[1] = script;
    for (int i = 1; i < argc; i++) args[i + 1] = argv[i];
    execv(python, args);
    perror("Stem Player: Python を起動できませんでした");
    return 1;
}

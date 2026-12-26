include(FetchContent)

# ruleid-next-line: cmake-url-git-dependency
FetchContent_Declare(
    external_codec
    GIT_REPOSITORY "https://github.com/example/codec.git"
    GIT_TAG main
)

# ok: cmake-url-git-dependency
find_package(ZLIB REQUIRED)

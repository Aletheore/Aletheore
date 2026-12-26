from conan import ConanFile


class Package(ConanFile):
    # ruleid-next-line: conan-floating-dependency-version
    requires = "fmt/[>=10.1.0 <11]"
    # ok: conan-floating-dependency-version
    safe_requires = "zlib/1.3.1"

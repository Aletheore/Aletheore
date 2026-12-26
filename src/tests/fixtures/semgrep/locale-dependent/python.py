import locale
key = locale.strxfrm(name)  # ruleid: locale-dependent-comparison
stable = name.lower()  # Unicode case mapping, independent of process locale

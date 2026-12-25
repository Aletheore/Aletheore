from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.upload_scanner import check_upload_handling


_UPLOAD_HANDLERS = [
    ("python", ".py", 'def upload_file(request):\n file = request.files["file"]\n file.save(destination)\n', "upload_file"),
    ("javascript", ".js", 'function uploadFile(req) { const file = req.file; fs.writeFile(destination, file.buffer, callback); }', "uploadFile"),
    ("typescript", ".ts", 'function uploadFile(req: Request) { const file = req.file; fs.writeFile(destination, file.buffer, callback); }', "uploadFile"),
    ("go", ".go", 'func uploadFile(w http.ResponseWriter, r *http.Request) { file, header, _ := r.FormFile("file"); dst, _ := os.Create(header.Filename); io.Copy(dst, file) }', "uploadFile"),
    ("rust", ".rs", 'async fn upload_file(mut multipart: Multipart) { let field = multipart.next_field().await; tokio::fs::write(path, bytes).await; }', "upload_file"),
    ("java", ".java", 'class R {\n public void uploadFile(MultipartFile file) { file.transferTo(new File(destination)); }\n}', "uploadFile"),
    ("kotlin", ".kt", 'fun uploadFile(file: MultipartFile) { file.transferTo(File(destination)) }', "uploadFile"),
    ("ruby", ".rb", 'def upload_file\n file = params[:file]\n File.open(destination, "wb").write(file.read)\nend\n', "upload_file"),
    ("php", ".php", '<?php\nfunction uploadFile() { move_uploaded_file($_FILES["file"]["tmp_name"], $destination); }', "uploadFile"),
    ("c", ".c", 'void upload_file() { uploaded_file *file = read_upload(); FILE *out = fopen(destination, "wb"); fwrite(file->data, 1, file->size, out); }', "upload_file"),
    ("cpp", ".cpp", 'void uploadFile() { auto file = parse_multipart(); std::ofstream out(destination); out.write(file.data(), file.size()); }', "uploadFile"),
    ("csharp", ".cs", 'class R {\n public void UploadFile(IFormFile file) { file.CopyTo(stream); }\n}', "UploadFile"),
    ("swift", ".swift", 'func uploadFile(_ file: HTTPFile) { FileManager.default.createFile(atPath: destination, contents: data) }', "uploadFile"),
]

_SAFE_UPLOAD_HANDLERS = [
    ("python", ".py", 'def upload_file(request):\n file = request.files["file"]\n if file.content_type not in allowed_types or file.size > MAX_UPLOAD_SIZE: raise ValueError()\n file.save(secure_filename(file.filename))\n', "upload_file"),
    ("javascript", ".js", 'async function uploadFile(req) { const file = req.file; if (!allowedTypes.includes(file.mimetype) || file.size > MAX_UPLOAD_SIZE) throw Error(); await fs.writeFile(safe_filename(file.originalname), file.buffer); }', "uploadFile"),
    ("typescript", ".ts", 'async function uploadFile(req: Request) { const file = req.file; if (!allowedTypes.includes(file.mimetype) || file.size > MAX_UPLOAD_SIZE) throw Error(); await fs.writeFile(safe_filename(file.originalname), file.buffer); }', "uploadFile"),
    ("go", ".go", 'func uploadFile(w http.ResponseWriter, r *http.Request) { file, header, _ := r.FormFile("file"); if !allowedTypes[header.Header.Get("Content-Type")] || header.Size > MAX_UPLOAD_SIZE { return }; dst, _ := os.Create(filepath.Base(header.Filename)); io.Copy(dst, file) }', "uploadFile"),
    ("rust", ".rs", 'async fn upload_file(mut multipart: Multipart) { let field = multipart.next_field().await; let content_type = field.content_type(); let file_size = field.size(); if !allowedTypes.contains(&content_type) || file_size > MAX_UPLOAD_SIZE { return; } let name = sanitize_filename(field.file_name()); tokio::fs::write(name, field.bytes().await).await; }', "upload_file"),
    ("java", ".java", 'class R {\n public void uploadFile(MultipartFile file) { if (!allowedTypes.contains(file.getContentType()) || file.getSize() > MAX_UPLOAD_SIZE) throw new IllegalArgumentException(); file.transferTo(Paths.get(file.getOriginalFilename()).getFileName().toFile()); }\n}', "uploadFile"),
    ("kotlin", ".kt", 'fun uploadFile(file: MultipartFile) { if (!allowedTypes.contains(file.contentType) || file.size > MAX_UPLOAD_SIZE) error("invalid"); file.transferTo(Paths.get(file.originalFilename).fileName.toFile()) }', "uploadFile"),
    ("ruby", ".rb", 'def upload_file\n file = params[:file]\n raise unless allowed_types.include?(file.content_type) && file.size < MAX_UPLOAD_SIZE\n File.open(File.basename(file.original_filename), "wb").write(file.read)\nend\n', "upload_file"),
    ("php", ".php", '<?php\nfunction uploadFile() { if (!in_array($_FILES["file"]["type"], $allowedTypes) || $_FILES["file"]["size"] > MAX_UPLOAD_SIZE) throw new Exception(); move_uploaded_file($_FILES["file"]["tmp_name"], basename($_FILES["file"]["name"])); }', "uploadFile"),
    ("c", ".c", 'void upload_file() { uploaded_file *file = read_upload(); if (!allowed_type(file->content_type) || file->size > MAX_UPLOAD_SIZE) return; FILE *out = fopen(basename(file->filename), "wb"); fwrite(file->data, 1, file->size, out); }', "upload_file"),
    ("cpp", ".cpp", 'void uploadFile() { auto file = parse_multipart(); if (!allowed_type(file.content_type) || file.size > MAX_UPLOAD_SIZE) return; std::ofstream out(basename(file.filename)); out.write(file.data(), file.size()); }', "uploadFile"),
    ("csharp", ".cs", 'class R {\n public void UploadFile(IFormFile file) { if (!allowedTypes.Contains(file.ContentType) || file.Length > MAX_UPLOAD_SIZE) throw new Exception(); file.CopyTo(File.Create(Path.GetFileName(file.FileName))); }\n}', "UploadFile"),
    ("swift", ".swift", 'func uploadFile(_ file: HTTPFile) { guard allowedTypes.contains(file.contentType), file.data.count < MAX_UPLOAD_SIZE else { return }; let name = URL(fileURLWithPath: file.filename).lastPathComponent; FileManager.default.createFile(atPath: name, contents: file.data) }', "uploadFile"),
]


def test_upload_review_signals_cover_every_supported_language(tmp_path):
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert {language for language, *_rest in _UPLOAD_HANDLERS} == supported
    endpoints = []
    for language, extension, source, handler in _UPLOAD_HANDLERS:
        path = f"routes{extension}"
        (tmp_path / path).write_text(source)
        endpoints.append({
            "method": "POST", "path": "/upload", "file": path,
            "line": 1, "handler": handler,
        })

    result = check_upload_handling(tmp_path, endpoints)

    assert len(result["findings"]) == len(supported)
    assert {finding["rule_id"] for finding in result["findings"]} == {
        "upload-storage-validation-review"
    }
    assert all("storage outside the web root" in finding["message"] for finding in result["findings"])
    assert result["tools_skipped"] == []


def test_upload_review_lists_only_unrecognized_validation_categories(tmp_path):
    (tmp_path / "routes.py").write_text(
        'def upload_file(request):\n'
        '    file = request.files["file"]\n'
        '    if file.content_type in allowed_types and file.size < MAX_UPLOAD_SIZE:\n'
        '        file.save(secure_filename(file.filename))\n'
    )

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.py",
        "line": 1, "handler": "upload_file",
    }])

    assert result["findings"] == [], [
        (finding["path"], finding["message"]) for finding in result["findings"]
    ]


def test_upload_validation_controls_cover_every_supported_language(tmp_path):
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert {language for language, *_rest in _SAFE_UPLOAD_HANDLERS} == supported
    endpoints = []
    for language, extension, source, handler in _SAFE_UPLOAD_HANDLERS:
        path = f"safe_routes{extension}"
        (tmp_path / path).write_text(source)
        endpoints.append({
            "method": "POST", "path": "/upload", "file": path,
            "line": 1, "handler": handler,
        })

    result = check_upload_handling(tmp_path, endpoints)

    assert result["findings"] == [], [
        (finding["path"], finding["message"]) for finding in result["findings"]
    ]
    assert result["tools_skipped"] == []


def test_upload_validation_words_in_comments_do_not_silence_review_hint(tmp_path):
    (tmp_path / "routes.py").write_text(
        "# content_type size_limit secure_filename\n"
        'def upload_file(request):\n'
        '    file = request.files["file"]\n'
        '    file.save(destination)\n'
    )

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.py",
        "line": 2, "handler": "upload_file",
    }])

    assert len(result["findings"]) == 1
    assert "type, size, filename" in result["findings"][0]["message"]


def test_upload_checks_after_storage_do_not_silence_review_hint(tmp_path):
    (tmp_path / "routes.py").write_text(
        'def upload_file(request):\n'
        '    file = request.files["file"]\n'
        '    file.save(destination)\n'
        '    if file.content_type not in allowed_types or file.size > MAX_UPLOAD_SIZE:\n'
        '        raise ValueError("invalid upload")\n'
        '    name = secure_filename(file.filename)\n'
    )

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.py",
        "line": 1, "handler": "upload_file",
    }])

    assert len(result["findings"]) == 1
    assert "type, size, filename" in result["findings"][0]["message"]
    assert result["findings"][0]["line"] == 3


def test_upload_filename_property_does_not_count_as_sanitization(tmp_path):
    (tmp_path / "routes.js").write_text(
        "function uploadFile(req) {\n"
        "  const file = req.file;\n"
        "  const name = file.fileName;\n"
        "  fs.writeFile(destination, file.buffer);\n"
        "}\n"
    )

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.js",
        "line": 1, "handler": "uploadFile",
    }])

    assert len(result["findings"]) == 1
    assert "type, size, filename" in result["findings"][0]["message"]


def test_upload_metadata_reads_do_not_count_as_type_or_size_validation(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def upload_file(request):\n"
        '    file = request.files["file"]\n'
        "    content_type = file.content_type\n"
        "    file_size = file.size\n"
        "    name = secure_filename(file.filename)\n"
        "    file.save(name)\n"
    )

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.py",
        "line": 1, "handler": "upload_file",
    }])

    assert len(result["findings"]) == 1
    assert "type, size" in result["findings"][0]["message"]


def test_upload_filename_sanitizer_must_reach_storage_call(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def upload_file(request):\n"
        '    file = request.files["file"]\n'
        "    if file.content_type not in allowed_types or file.size > MAX_UPLOAD_SIZE: raise ValueError()\n"
        "    safe_name = secure_filename(file.filename)\n"
        "    file.save(destination)\n"
    )

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.py",
        "line": 1, "handler": "upload_file",
    }])

    assert len(result["findings"]) == 1
    assert "filename" in result["findings"][0]["message"]


def test_upload_assigned_filename_sanitizer_is_accepted_when_stored(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def upload_file(request):\n"
        '    file = request.files["file"]\n'
        "    if file.content_type not in allowed_types or file.size > MAX_UPLOAD_SIZE: raise ValueError()\n"
        "    safe_name = secure_filename(file.filename)\n"
        "    file.save(safe_name)\n"
    )

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.py",
        "line": 1, "handler": "upload_file",
    }])

    assert result["findings"] == []


def test_upload_filename_sanitizer_alias_overwrite_does_not_count(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def upload_file(request):\n"
        '    file = request.files["file"]\n'
        "    if file.content_type not in allowed_types or file.size > MAX_UPLOAD_SIZE: raise ValueError()\n"
        "    safe_name = secure_filename(file.filename)\n"
        "    safe_name = file.filename\n"
        "    file.save(safe_name)\n"
    )

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.py",
        "line": 1, "handler": "upload_file",
    }])

    assert len(result["findings"]) == 1
    assert "filename" in result["findings"][0]["message"]


def test_upload_filename_alias_concatenated_with_raw_name_does_not_count(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def upload_file(request):\n"
        '    file = request.files["file"]\n'
        "    if file.content_type not in allowed_types or file.size > MAX_UPLOAD_SIZE: raise ValueError()\n"
        "    safe_name = secure_filename(file.filename)\n"
        "    file.save(safe_name + file.filename)\n"
    )

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.py",
        "line": 1, "handler": "upload_file",
    }])

    assert len(result["findings"]) == 1
    assert "filename" in result["findings"][0]["message"]


def test_upload_size_comparison_does_not_claim_type_validation(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def upload_file(request):\n"
        '    file = request.files["file"]\n'
        "    if file.size > MAX_UPLOAD_SIZE: raise ValueError()\n"
        "    file.save(file.filename)\n"
    )

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.py",
        "line": 1, "handler": "upload_file",
    }])

    assert len(result["findings"]) == 1
    assert "type, filename" in result["findings"][0]["message"]


def test_upload_review_reports_unisolatable_handlers_and_ignores_non_upload_routes(tmp_path):
    (tmp_path / "routes.py").write_text('app.post("/upload", inline_handler)\n')

    result = check_upload_handling(tmp_path, [
        {"method": "POST", "path": "/upload", "file": "routes.py", "line": 1, "handler": "<inline handler>"},
        {"method": "POST", "path": "/users", "file": "routes.py", "line": 1, "handler": "inline_handler"},
    ])

    assert result["findings"] == []
    assert len(result["tools_skipped"]) == 1
    assert "could not be isolated" in result["tools_skipped"][0]


def test_upload_scanner_checks_large_source_and_handler_beyond_old_caps(tmp_path):
    source = tmp_path / "routes.py"
    source.write_text(
        "# " + ("large source padding " * 30_000) + "\n"
        "def upload_file(request):\n"
        + '    file = request.files["file"]\n'
        + "    # large handler padding\n" * 5_000
        + "    if file.content_type not in allowed_types or file.size > MAX_UPLOAD_SIZE:\n"
        + "        raise ValueError()\n"
        + "    file.save(secure_filename(file.filename))\n",
        encoding="utf-8",
    )
    assert source.stat().st_size > 512_000

    result = check_upload_handling(tmp_path, [{
        "method": "POST", "path": "/upload", "file": "routes.py",
        "line": 1, "handler": "upload_file",
    }])

    assert result["findings"] == []
    assert result["tools_skipped"] == []

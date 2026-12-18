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

    assert result["findings"] == []


def test_upload_review_reports_unisolatable_handlers_and_ignores_non_upload_routes(tmp_path):
    (tmp_path / "routes.py").write_text('app.post("/upload", inline_handler)\n')

    result = check_upload_handling(tmp_path, [
        {"method": "POST", "path": "/upload", "file": "routes.py", "line": 1, "handler": "<inline handler>"},
        {"method": "POST", "path": "/users", "file": "routes.py", "line": 1, "handler": "inline_handler"},
    ])

    assert result["findings"] == []
    assert len(result["tools_skipped"]) == 1
    assert "could not be isolated" in result["tools_skipped"][0]

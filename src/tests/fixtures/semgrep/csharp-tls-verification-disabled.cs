using System.Net.Http;

class InsecureTls
{
    HttpClientHandler handler = new HttpClientHandler
    {
        ServerCertificateCustomValidationCallback = (message, cert, chain, errors) => true // ruleid: csharp-tls-verification-disabled
    };
    HttpClientHandler safeHandler = new HttpClientHandler
    {
        ServerCertificateCustomValidationCallback = (message, cert, chain, errors) => errors == SslPolicyErrors.None // ok: csharp-tls-verification-disabled
    };
}

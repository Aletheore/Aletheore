using System.Xml.XPath;
class Search {
    void Find(XPathNavigator navigator) {
        navigator.Select("//user[@name='" + Request.Query["name"] + "']"); // ruleid: csharp-xpath-injection
        navigator.Select("//user[@name='fixed']"); // ok: csharp-xpath-injection
    }
}

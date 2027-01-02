package xmlconfig

import "github.com/lestrrat-go/helium"
import (
	"github.com/lestrrat-go/libxml2"
	"github.com/lestrrat-go/libxml2/parser"
)

func unsafeParser() {
	_ = helium.NewParser().BlockXXE(false) // ruleid: go-xml-external-entities-enabled
	parser := helium.NewParser()
	_ = parser.LoadExternalDTD(true) // ruleid: go-xml-external-entities-enabled
}

func safeParser() {
	_ = helium.NewParser().BlockXXE(true) // ok: go-xml-external-entities-enabled
	parser := helium.NewParser()
	_ = parser.LoadExternalDTD(false) // ok: go-xml-external-entities-enabled
	_ = helium.NewParser() // ok: go-xml-external-entities-enabled
}

func unsafeLegacyParser(xml string) {
	_ = parser.New(parser.XMLParseNoEnt) // ruleid: go-xml-external-entities-enabled
	_ = parser.New(parser.XMLParseDTDLoad) // ruleid: go-xml-external-entities-enabled
	_, _ = libxml2.ParseString(xml, parser.XMLParseDTDAttr) // ruleid: go-xml-external-entities-enabled
	_, _ = libxml2.ParseString(xml, parser.XMLParseDTDValid) // ruleid: go-xml-external-entities-enabled
}

func safeLegacyParser(xml string) {
	_ = parser.New(parser.XMLParseRecover) // ok: go-xml-external-entities-enabled
	_, _ = libxml2.ParseString(xml, parser.XMLParseNoWarning) // ok: go-xml-external-entities-enabled
}

func aliasedLegacyParser(xml string) {
	options := parser.XMLParseNoEnt | parser.XMLParseRecover
	forwarded := options
	_, _ = libxml2.ParseString(xml, forwarded) // native-hit: go-xml-external-entities-enabled
	options = parser.XMLParseRecover
	_, _ = libxml2.ParseString(xml, options) // native-ok: go-xml-external-entities-enabled
}

func conditionalLegacyParser(xml string, unsafe bool) {
	options := parser.XMLParseRecover
	if unsafe {
		options = parser.XMLParseNoEnt
	}
	_, _ = libxml2.ParseString(xml, options) // native-hit: go-xml-external-entities-enabled
}

func mixedLegacyParser(xml string, additionalOptions int) {
	options := parser.XMLParseRecover | additionalOptions
	_, _ = libxml2.ParseString(xml, options) // native-hit: go-xml-external-entities-enabled
}

function Greeting({ req }) {
  const name = req.query.name;
  return <div dangerouslySetInnerHTML={{__html: name}} />; // ruleid: javascript-xss-taint
}

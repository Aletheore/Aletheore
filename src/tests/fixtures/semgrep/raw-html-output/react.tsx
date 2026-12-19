return <div dangerouslySetInnerHTML={{ __html: userInput }} />; // ruleid: raw-html-output
return <div>{userInput}</div>; // ok: raw-html-output

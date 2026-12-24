import test from "node:test";
import assert from "node:assert/strict";
import { DEFAULT_MACRO_INPUTS } from "./macroInputs.js";
import { compatible, sharedInputs, shareLink, validRun } from "./scenarioRuns.js";
const run = {id:"a",model:"ridge",bundle:"scenario-playground-ridge-v1.0.0",inputs:DEFAULT_MACRO_INPUTS,snapshot:1,baseline:"2024-07-03",horizon:21,cutoff:"2024-07-03T17:00Z",refreshed:"2024-07-04T16:00Z"};

test("shared assumptions require exactly eight finite, bounded fields and the pinned bundle", () => {
  const url = new URL(shareLink(run,"https://example.org"));
  assert.deepEqual(sharedInputs(url.search).inputs,run.inputs);
  for (const invalid of [{}, {...run.inputs,unexpected:1}, {...run.inputs,vixChangePoints:"9"}, {...run.inputs,oilPriceChange:31}]) {
    url.searchParams.set("scenario",JSON.stringify(invalid));
    assert.equal(sharedInputs(url.search).inputs,undefined);
  }
  url.searchParams.set("scenario",JSON.stringify(run.inputs));
  url.searchParams.set("bundle","unavailable");
  assert.equal(sharedInputs(url.search).inputs,undefined);
  assert.equal(sharedInputs("?scenario=%7B").inputs,undefined);
  assert.equal(validRun(run),false);
});

test("a comparison must hold state, model and horizon constant", () => {
  const b = {...run,id:"b"};
  assert.equal(compatible(run,b),true);
  for (const key of ["baseline","snapshot","bundle","model","refreshed","cutoff","horizon"]) {
    assert.equal(compatible(run,{...b,[key]:"another"}),false);
  }
  assert.equal(compatible(run,run),false);
});

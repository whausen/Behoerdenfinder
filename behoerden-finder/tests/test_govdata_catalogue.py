import copy
import json
import os
from pathlib import Path
import unittest

from behoerden_finder import govdata_catalogue as g

CFG = Path(__file__).resolve().parents[2] / "config/gemfa/finanzamt_kommunal_nrw.json"


def html(*models, fake_text="", split=False):
    data = ""
    if fake_text:
        data += "1:T%x,%s" % (len(fake_text.encode()), fake_text)
    for i, model in enumerate(models, 2):
        data += f"{i:x}:" + json.dumps(model, ensure_ascii=False) + "\n"
    chunks = [data[:len(data)//2], data[len(data)//2:]] if split else [data]
    return "<h1>Stadtteile Köln</h1>" + "".join(
        "<script>self.__next_f.push(" + json.dumps([1, chunk], ensure_ascii=False) + ")</script>"
        for chunk in chunks
    )


class Tests(unittest.TestCase):
    def setUp(self):
        self.city = json.loads(CFG.read_text())["cities"]["05315000"]
        self.resource = dict(id=self.city["catalogue_resource"], name="Stadtteil JSON",
                             formatShort="JSON", url=self.city["url"]+"/query?f=pjson",
                             license={"id":g.ZERO,"open":True,"active":True})
        self.other = {**copy.deepcopy(self.resource), "id":"different", "name":"Stadtteil KMZ", "formatShort":"KMZ"}
        self.ds = dict(id=self.city["catalogue_dataset_id"], name=self.city["catalogue_dataset_slug"],
                       title="Stadtteile Köln",type="DATASET",resources=[self.other,self.resource])

    def test_invisible_license_and_split_flight(self):
        proof=g.verify(html(["$", "component", {"data":self.ds}],fake_text="Köln\n3:{not JSON}\n",split=True),self.city)
        self.assertEqual(proof["resource_id"],self.resource["id"])
        self.assertEqual(proof["license_id"],g.ZERO)

    def test_wrong_resource_license_rejected_even_if_other_is_open(self):
        self.resource["license"]["id"]="not-zero"
        with self.assertRaises(ValueError):g.verify(html(self.ds),self.city)

    def test_missing_resource_license_rejected(self):
        del self.resource["license"]
        with self.assertRaises(ValueError):g.verify(html(self.ds),self.city)

    def test_inactive_license_rejected(self):
        self.resource["license"]["active"]=False
        with self.assertRaises(ValueError):g.verify(html(self.ds),self.city)

    def test_mismatching_endpoint(self):
        for url in (self.city["url"]+"0/query?f=pjson",
                    self.city["url"]+"/query.evil?f=pjson",
                    self.city["url"].replace("geoportal.stadt-koeln.de","other.example")+"/query?f=pjson"):
            self.resource["url"]=url
            with self.assertRaises(ValueError):g.verify(html(self.ds),self.city)

    def test_title_and_dataset_identity_guard(self):
        for key in ("title","name","id"):
            bad=copy.deepcopy(self.ds);bad[key]="other"
            with self.assertRaises(ValueError):g.verify(html(bad),self.city)

    def test_duplicate_or_conflicting_resource(self):
        bad=copy.deepcopy(self.ds);bad["resources"].append(copy.deepcopy(self.resource))
        with self.assertRaises(ValueError):g.verify(html(bad),self.city)
        bad=copy.deepcopy(self.ds);bad["resources"][1]["license"]["id"]="different"
        with self.assertRaises(ValueError):g.verify(html(self.ds,bad),self.city)

    def test_html_or_flight_text_not_evidence(self):
        with self.assertRaises(ValueError):g.verify("<p>Stadtteile Köln " + g.ZERO+"</p>",self.city)
        with self.assertRaises(ValueError):g.verify(html({},fake_text=json.dumps(self.ds)),self.city)

    def test_truncated_flight(self):
        with self.assertRaises(ValueError):
            g.verify(html(self.ds).replace("\\n\"])", "\"])"),self.city)

    @unittest.skipUnless(os.environ.get("NRW_SOURCECHECK"),"Optionale Originalquellen-Prüfung")
    def test_original_koeln(self):
        p=Path(os.environ["NRW_SOURCECHECK"])/"koeln-catalogue.html"
        proof=g.verify(p.read_text(encoding="utf-8-sig"),self.city)
        self.assertEqual(proof["resource_id"],self.city["catalogue_resource"])


if __name__=="__main__":
    unittest.main()

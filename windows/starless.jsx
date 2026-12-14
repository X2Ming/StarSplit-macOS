#target photoshop
(function () {
    var folder = File($.fileName).parent;
    var previous = app.documents.length ? app.activeDocument : null;
    var dialogs = app.displayDialogs;
    var doc = null;
    var result = "ok";
    try {
        app.displayDialogs = DialogModes.NO;
        doc = app.open(new File(folder + "/input.tif"));
        var parameters = new ActionDescriptor();
        // RC-Astro StarXTerminator 2.0.6 的 Large Tile Overlap。
        parameters.putDouble(charIDToTypeID("ovSX"), 0.5);
        executeAction(stringIDToTypeID("68CF4C93-0DB7-4F64-957A-DBE5EFBD075F"),
                      parameters, DialogModes.NO);
        if (!/StarXTerminator/i.test(doc.activeHistoryState.name)) {
            throw new Error("StarXTerminator 未完成，请检查插件和授权");
        }
        var options = new TiffSaveOptions();
        options.embedColorProfile = true;
        options.layers = false;
        options.imageCompression = TIFFEncoding.NONE;
        doc.saveAs(new File(folder + "/starless.tif"), options, true, Extension.LOWERCASE);
    } catch (error) {
        result = "StarXTerminator · " + error.message;
    } finally {
        try {
            if (doc) doc.close(SaveOptions.DONOTSAVECHANGES);
            if (previous) app.activeDocument = previous;
        } catch (cleanupError) {
            result = cleanupError.message;
        }
        app.displayDialogs = dialogs;
        var report = new File(folder + "/status.tmp");
        report.encoding = "UTF-8";
        if (report.open("w")) {
            report.write(result);
            report.close();
            report.rename("status.txt");
        }
    }
})();
